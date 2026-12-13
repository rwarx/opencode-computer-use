"""Static guards for manual desktop tests: never import or execute them."""
import ast
from pathlib import Path

import pytest


TESTS_DIR = Path(__file__).resolve().parent
E2E_SCRIPTS = sorted(TESTS_DIR.glob("e2e_*.py"))


def parse(path):
    return ast.parse(path.read_text(encoding="utf-8"))


def calls(tree, name):
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and ((isinstance(node.func, ast.Name) and node.func.id == name)
             or (isinstance(node.func, ast.Attribute) and node.func.attr == name))
    ]


@pytest.mark.parametrize("path", E2E_SCRIPTS, ids=lambda path: path.name)
def test_manual_scripts_use_managed_server_without_machine_paths(path):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert "C:\\Users\\" not in source
    assert not calls(tree, "Popen"), "subprocess ownership belongs in the shared helper"
    scopes = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
    assert any(
        isinstance(item.context_expr, ast.Call)
        and isinstance(item.context_expr.func, ast.Name)
        and item.context_expr.func.id == "mcp_server"
        and isinstance(item.optional_vars, ast.Name)
        and item.optional_vars.id == "p"
        for scope in scopes for item in scope.items
    ), "all manual server use must have exception-safe cleanup"


@pytest.mark.parametrize("name", ["e2e_notepad.py", "e2e_cyrillic.py"])
def test_saved_files_are_scoped_to_unique_temporary_directories(name):
    tree = parse(TESTS_DIR / name)
    assert not calls(tree, "expanduser")
    assert not calls(tree, "remove")
    assert not calls(tree, "unlink")
    scopes = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
    temp_scopes = [
        scope for scope in scopes
        if any(isinstance(item.context_expr, ast.Call)
               and isinstance(item.context_expr.func, ast.Name)
               and item.context_expr.func.id == "TemporaryDirectory"
               for item in scope.items)
    ]
    assert temp_scopes, "saved files require automatic temporary-directory cleanup"
    scope = temp_scopes[0]
    assert any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "TARGET"
                for target in node.targets)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name) and node.value.func.id == "str"
        and ast.unparse(node.value.args[0]).startswith("Path(temporary_dir) /")
        for node in ast.walk(scope)
    ), "the Save As target must be inside the unique temporary directory"
    assert calls(scope, "mcp_server"), "the server must close before its temp files"
    assert not calls(scope, "open"), "use Path readers so saved file handles close on failure"


def test_server_helper_preserves_environment_and_cleans_up_on_failure():
    path = TESTS_DIR / "_e2e_support.py"
    assert path.is_file(), "manual tests need a shared exception-safe server helper"
    tree = parse(path)
    source = ast.unparse(tree)
    assert "Path(__file__).resolve().parents[1]" in source
    assert "os.environ.copy()" in source
    assert "env.update(overrides)" in source
    assert any(
        ast.unparse(call.func) == "env.get"
        and call.args and isinstance(call.args[0], ast.Constant)
        and call.args[0].value == "PYTHONPATH"
        for call in calls(tree, "get")
    )
    assert "os.pathsep.join" in source
    assert "str(REPO_ROOT / 'src')" in source
    popen = calls(tree, "Popen")
    assert len(popen) == 1
    kwargs = {keyword.arg: keyword.value for keyword in popen[0].keywords}
    assert ast.unparse(kwargs["cwd"]) == "REPO_ROOT"
    assert ast.unparse(kwargs["env"]) == "env"
    assert "sys.executable" in ast.unparse(popen[0].args[0])
    cleanup = [node for node in ast.walk(tree)
               if isinstance(node, ast.Try) and node.finalbody
               and any(isinstance(child, ast.Yield)
                       for statement in node.body for child in ast.walk(statement))]
    assert cleanup, "yield must be protected by finally"
    final = ast.Module(body=cleanup[0].finalbody, type_ignores=[])
    assert calls(final, "kill")
    assert calls(final, "wait")
    assert calls(final, "close")
