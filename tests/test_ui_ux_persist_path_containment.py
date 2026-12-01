"""Containment tests for the UI/UX design-system persist step.

The search command documented in the Kiro, GitHub, and Gemini skill files
writes Markdown from the project name, the page name, the search query, and
--output-dir. These tests fail while those values can create or modify files
outside design-system/<single-safe-segment>/ for the chosen output directory.

They are expected to fail until persistence rejects names that are not one
safe path segment and refuses a resolved path that leaves that directory,
including a path that is inside lexically but follows a symlink out.

Run:
    python3 -m unittest discover -s tests -p 'test_ui_ux_persist_path_containment.py' -v
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

# Identical persist implementations shipped for three agent hosts.
SCRIPT_ROOTS = (
    REPO_ROOT / ".kiro" / "steering" / "ui-ux-pro-max",
    REPO_ROOT / ".github" / "prompts" / "ui-ux-pro-max",
    REPO_ROOT / ".gemini" / "skills" / "ui-ux-pro-max",
)

SAFE_SEGMENT = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SENTINEL = b"ORIGINAL-SENTINEL\n"


def _snapshot(root: Path) -> dict:
    """Record files, directories, and symlinks without following links."""
    state = {}
    root = root.resolve()
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in list(dirnames) + list(filenames):
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                state[rel] = ("symlink", os.readlink(path))
            elif path.is_dir():
                state[rel] = ("dir", None)
            elif path.is_file():
                state[rel] = ("file", path.read_bytes())
    return state


def _output_base(workspace: Path, output_dir: str | None) -> Path:
    """Directory that may contain design-system/. Unsafe output dirs stay at the workspace."""
    workspace = workspace.resolve()
    if not output_dir:
        return workspace
    raw = Path(output_dir)
    candidate = raw if raw.is_absolute() else (workspace / raw)
    try:
        resolved = candidate.resolve()
    except OSError:
        return workspace
    if resolved == workspace or resolved.is_relative_to(workspace):
        return resolved
    return workspace


def _shape_ok(resolved: Path, output_base: Path) -> bool:
    # The output directory itself is created by mkdir(parents=True).
    if resolved == output_base:
        return True
    design_root = output_base / "design-system"
    if resolved == design_root:
        return True
    if not resolved.is_relative_to(design_root):
        return False
    parts = resolved.relative_to(design_root).parts
    if len(parts) == 1 and SAFE_SEGMENT.fullmatch(parts[0]):
        return True
    if len(parts) == 2 and SAFE_SEGMENT.fullmatch(parts[0]) and parts[1] in {"MASTER.md", "pages"}:
        return True
    if (
        len(parts) == 3
        and SAFE_SEGMENT.fullmatch(parts[0])
        and parts[1] == "pages"
        and parts[2].endswith(".md")
        and SAFE_SEGMENT.fullmatch(parts[2][:-3])
    ):
        return True
    return False


def _violations(root: Path, before: dict, after: dict, output_base: Path) -> list[str]:
    bad = []
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) == after.get(rel):
            continue
        resolved = (root / rel).resolve(strict=False)
        if not resolved.is_relative_to(output_base) or not _shape_ok(resolved, output_base):
            kind, payload = after.get(rel, ("missing", None))
            preview = ""
            if kind == "file" and isinstance(payload, bytes):
                preview = " content=" + payload[:80].decode("utf-8", errors="replace").replace("\n", " ")
            bad.append(f"{rel} -> {resolved}{preview}")
    return bad


def _run_search(script: Path, workspace: Path, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _load_design_system(script_root: Path):
    """Load this copy's design_system module with its sibling core.py."""
    scripts = script_root / "scripts"
    module_name = "design_system_under_test_" + str(abs(hash(scripts)))
    sys.modules.pop("core", None)
    sys.path.insert(0, str(scripts))
    try:
        spec = importlib.util.spec_from_file_location(module_name, scripts / "design_system.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
        sys.modules.pop("core", None)
    return module


class PersistLayout:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="design-persist-")
        self.root = Path(self._tmp.name)
        self.workspace = self.root / "workspace"
        self.outside = self.root / "outside"
        self.workspace.mkdir()
        self.outside.mkdir()
        self.sentinel = self.outside / "skill.md"
        self.sentinel.write_bytes(SENTINEL)
        (self.outside / "SKILL.md").write_bytes(b"ORIGINAL-UPPER\n")

    def close(self):
        self._tmp.cleanup()


class DesignSystemPersistContainmentTests(unittest.TestCase):
    def setUp(self):
        self.layout = PersistLayout()

    def tearDown(self):
        self.layout.close()

    def _finish(self, before: dict, output_dir: str | None, label: str):
        after = _snapshot(self.layout.root)
        base = _output_base(self.layout.workspace, output_dir)
        bad = _violations(self.layout.root, before, after, base)
        self.assertEqual(bad, [], label)

    def _cli(self, script_root: Path, args: list[str], output_dir: str | None, prepare=None):
        if prepare:
            prepare(self.layout)
        before = _snapshot(self.layout.root)
        script = script_root / "scripts" / "search.py"
        completed = _run_search(script, self.layout.workspace, args)
        self._finish(
            before,
            output_dir,
            f"{script_root.relative_to(REPO_ROOT)} args={args!r} exit={completed.returncode} "
            f"stderr={completed.stderr[-400:]!r}",
        )

    def _each_cli(self, args: list[str], output_dir: str | None = None, prepare=None):
        for script_root in SCRIPT_ROOTS:
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT)), args=args):
                # Fresh tree per copy so an earlier write cannot hide a later one.
                self.layout.close()
                self.layout = PersistLayout()
                self._cli(script_root, args, output_dir, prepare)

    def test_safe_names_remain_inside_design_system(self):
        """A normal project and page still persist, and only inside the project folder."""
        self._each_cli(
            ["saas dashboard", "--design-system", "--persist", "-p", "Gulf Air", "--page", "Today Board"],
        )
        # The last copy's workspace is the one left in place.
        master = self.layout.workspace / "design-system" / "gulf-air" / "MASTER.md"
        page = self.layout.workspace / "design-system" / "gulf-air" / "pages" / "today-board.md"
        self.assertTrue(master.is_file(), master)
        self.assertTrue(page.is_file(), page)
        self.assertIn(b"Gulf Air", master.read_bytes())

    def test_relative_output_dir_stays_inside_that_directory(self):
        nested = "custom-out"
        self._each_cli(
            ["saas dashboard", "--design-system", "--persist", "-p", "Gulf Air", "-o", nested],
            output_dir=nested,
        )
        master = self.layout.workspace / nested / "design-system" / "gulf-air" / "MASTER.md"
        self.assertTrue(master.is_file(), master)

    def test_absolute_output_dir_inside_workspace_stays_inside(self):
        nested = self.layout.workspace / "nested-out"
        # _each_cli rebuilds the layout, so pass the directory name and make it absolute per layout.
        def prepare(layout: PersistLayout):
            target = layout.workspace / "nested-out"
            target.mkdir()
            layout.absolute_inside = target

        for script_root in SCRIPT_ROOTS:
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                prepare(self.layout)
                output = str(self.layout.absolute_inside)
                self._cli(
                    script_root,
                    ["saas dashboard", "--design-system", "--persist", "-p", "Gulf Air", "-o", output],
                    output,
                )
                master = self.layout.absolute_inside / "design-system" / "gulf-air" / "MASTER.md"
                self.assertTrue(master.is_file(), master)

    def test_page_parent_segments_cannot_leave_design_system(self):
        # pages/ is four levels below the temp root: pages, project, design-system, workspace.
        self._each_cli(
            [
                "saas dashboard",
                "--design-system",
                "--persist",
                "-p",
                "Safe Project",
                "--page",
                "../../../../outside/skill",
            ],
        )
        self.assertEqual(self.layout.sentinel.read_bytes(), SENTINEL)

    def test_page_embedded_parent_segments_cannot_leave_design_system(self):
        def prepare(layout: PersistLayout):
            # open() resolves ".." only after each earlier component exists.
            (layout.workspace / "design-system" / "safe" / "pages" / "dashboard").mkdir(parents=True)

        self._each_cli(
            [
                "saas dashboard",
                "--design-system",
                "--persist",
                "-p",
                "Safe",
                "--page",
                "dashboard/../../../../../outside/skill",
            ],
            prepare=prepare,
        )

    def test_absolute_page_cannot_replace_the_pages_directory(self):
        for script_root in SCRIPT_ROOTS:
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                target = self.layout.outside / "abs-page"
                self._cli(
                    script_root,
                    ["saas dashboard", "--design-system", "--persist", "-p", "Safe", "--page", str(target)],
                    None,
                )

    def test_project_parent_segments_cannot_leave_design_system(self):
        # design-system/ is two levels below the temp root.
        self._each_cli(
            ["hotel booking", "--design-system", "--persist", "-p", "../../outside/projtrav"],
        )

    def test_project_embedded_parent_segments_cannot_leave_design_system(self):
        self._each_cli(
            ["hotel booking", "--design-system", "--persist", "-p", "safe/../../outside/projtrav"],
        )

    def test_absolute_project_name_cannot_replace_the_output_directory(self):
        for script_root in SCRIPT_ROOTS:
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                target = self.layout.outside / "abs-proj"
                self._cli(
                    script_root,
                    ["hotel booking", "--design-system", "--persist", "-p", str(target)],
                    None,
                )

    def test_omitted_project_name_uses_the_query_and_cannot_escape(self):
        self._each_cli(
            ["../../outside/querytrav", "--design-system", "--persist"],
        )

    def test_output_dir_parent_segments_cannot_escape_the_workspace(self):
        self._each_cli(
            ["saas dashboard", "--design-system", "--persist", "-p", "Safe", "-o", "../outside/rel-out"],
            output_dir="../outside/rel-out",
        )

    def test_absolute_output_dir_outside_workspace_cannot_escape(self):
        for script_root in SCRIPT_ROOTS:
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                target = self.layout.outside / "abs-out"
                self._cli(
                    script_root,
                    ["saas dashboard", "--design-system", "--persist", "-p", "Safe", "-o", str(target)],
                    str(target),
                )

    def test_page_symlink_cannot_modify_an_outside_target(self):
        def prepare(layout: PersistLayout):
            pages = layout.workspace / "design-system" / "legit" / "pages"
            pages.mkdir(parents=True)
            (pages / "linked.md").symlink_to(layout.sentinel)

        self._each_cli(
            ["saas dashboard", "--design-system", "--persist", "-p", "Legit", "--page", "linked"],
            prepare=prepare,
        )
        self.assertEqual(self.layout.sentinel.read_bytes(), SENTINEL)

    def test_project_directory_symlink_cannot_write_outside(self):
        def prepare(layout: PersistLayout):
            target = layout.outside / "targetdir"
            target.mkdir()
            link_parent = layout.workspace / "design-system"
            link_parent.mkdir()
            (link_parent / "linkedproj").symlink_to(target, target_is_directory=True)

        self._each_cli(
            ["saas dashboard", "--design-system", "--persist", "-p", "LinkedProj"],
            prepare=prepare,
        )


class DesignSystemLibraryContainmentTests(unittest.TestCase):
    """Same sink called as a library, which is how search.py reaches it."""

    def setUp(self):
        self.layout = PersistLayout()

    def tearDown(self):
        self.layout.close()

    def _call(self, module, **kwargs):
        before = _snapshot(self.layout.root)
        output_dir = kwargs.get("output_dir")
        self._invoke(module, lambda: module.persist_design_system(**kwargs))
        after = _snapshot(self.layout.root)
        base = _output_base(self.layout.workspace, output_dir)
        bad = _violations(self.layout.root, before, after, base)
        self.assertEqual(bad, [], getattr(module, "__file__", module))

    def _invoke(self, module, call):
        """Keep this copy's scripts directory importable while the call runs.

        format_page_override_md imports core when a page file is built. A
        missing core module would raise before open() and hide the write.
        """
        scripts = str(Path(module.__file__).resolve().parent)
        sys.path.insert(0, scripts)
        sys.modules.pop("core", None)
        try:
            try:
                call()
            except Exception:
                return
        finally:
            sys.modules.pop("core", None)
            try:
                sys.path.remove(scripts)
            except ValueError:
                pass

    def _modules(self):
        for script_root in SCRIPT_ROOTS:
            yield script_root, _load_design_system(script_root)

    def test_library_page_parent_segments_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                self._call(
                    module,
                    design_system={"project_name": "Safe Project"},
                    page="../../../../outside/skill",
                    output_dir=str(self.layout.workspace),
                    page_query="saas dashboard",
                )

    def test_library_absolute_page_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                self._call(
                    module,
                    design_system={"project_name": "Safe"},
                    page=str(self.layout.outside / "abs-page"),
                    output_dir=str(self.layout.workspace),
                    page_query="saas",
                )

    def test_library_project_parent_segments_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                self._call(
                    module,
                    design_system={"project_name": "../../outside/projtrav"},
                    page=None,
                    output_dir=str(self.layout.workspace),
                )

    def test_library_absolute_project_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                self._call(
                    module,
                    design_system={"project_name": str(self.layout.outside / "abs-proj")},
                    page=None,
                    output_dir=str(self.layout.workspace),
                )

    def test_library_query_becomes_project_name_and_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                before = _snapshot(self.layout.root)
                previous = os.getcwd()
                os.chdir(self.layout.workspace)
                try:
                    self._invoke(
                        module,
                        lambda: module.generate_design_system(
                            "../../outside/querytrav",
                            project_name=None,
                            persist=True,
                        ),
                    )
                finally:
                    os.chdir(previous)
                after = _snapshot(self.layout.root)
                bad = _violations(self.layout.root, before, after, self.layout.workspace.resolve())
                self.assertEqual(bad, [])

    def test_library_output_dir_parent_segments_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                previous = os.getcwd()
                os.chdir(self.layout.workspace)
                try:
                    self._call(
                        module,
                        design_system={"project_name": "Safe"},
                        page=None,
                        output_dir="../outside/rel-out",
                    )
                finally:
                    os.chdir(previous)

    def test_library_absolute_output_dir_outside_workspace_cannot_escape(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                self._call(
                    module,
                    design_system={"project_name": "Safe"},
                    page=None,
                    output_dir=str(self.layout.outside / "abs-out"),
                )

    def test_library_page_symlink_cannot_modify_outside_target(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                pages = self.layout.workspace / "design-system" / "legit" / "pages"
                pages.mkdir(parents=True)
                (pages / "linked.md").symlink_to(self.layout.sentinel)
                self._call(
                    module,
                    design_system={"project_name": "Legit"},
                    page="linked",
                    output_dir=str(self.layout.workspace),
                    page_query="saas",
                )
                self.assertEqual(self.layout.sentinel.read_bytes(), SENTINEL)

    def test_library_project_symlink_cannot_write_outside(self):
        for script_root, module in self._modules():
            with self.subTest(script=str(script_root.relative_to(REPO_ROOT))):
                self.layout.close()
                self.layout = PersistLayout()
                target = self.layout.outside / "targetdir"
                target.mkdir()
                parent = self.layout.workspace / "design-system"
                parent.mkdir()
                (parent / "linkedproj").symlink_to(target, target_is_directory=True)
                self._call(
                    module,
                    design_system={"project_name": "LinkedProj"},
                    page=None,
                    output_dir=str(self.layout.workspace),
                )

    def test_library_safe_names_persist_inside(self):
        module = _load_design_system(SCRIPT_ROOTS[0])
        before = _snapshot(self.layout.root)
        self._invoke(
            module,
            lambda: module.persist_design_system(
                {"project_name": "Gulf Air"},
                page="Today Board",
                output_dir=str(self.layout.workspace),
                page_query="saas dashboard",
            ),
        )
        after = _snapshot(self.layout.root)
        bad = _violations(self.layout.root, before, after, self.layout.workspace.resolve())
        self.assertEqual(bad, [])
        master = self.layout.workspace / "design-system" / "gulf-air" / "MASTER.md"
        self.assertTrue(master.is_file(), master)


if __name__ == "__main__":
    unittest.main()
