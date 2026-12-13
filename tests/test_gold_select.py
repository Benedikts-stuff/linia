import hashlib
from collections import Counter
from liniennetz.data.select import select_tasks, subsample, write_selection
from liniennetz.data.tasks import Task
from liniennetz.labels.gold import fix_functions, touched_files
from tests.helpers import FIX, FIXDIR

import pytest
from liniennetz.data.select import allocate, eligible
from liniennetz.data.tasks import load_tasks_jsonl

SIZES = {"dev": 3, "test": 12, "reserve_a": 3, "reserve_b": 3}

def patch(name):
    return (FIXDIR / "patches" / name).read_text()

def sources(*paths):
    return {p: (FIX / p).read_text() for p in paths}

def test_changed_lines_map_to_function():
    assert touched_files(patch("discount.diff")) == {"shop/pricing.py"}
    assert fix_functions(patch("discount.diff"), sources("shop/pricing.py")) == {"shop/pricing.py::apply_discount"}

def test_module_level_change_has_no_fix_function():
    assert fix_functions(patch("module_only.diff"), sources("shop/repo.py")) == set()

def test_added_line_inside_body_counts():
    assert fix_functions(patch("inside_body.diff"), sources("shop/repo.py")) == {"shop/repo.py::save_order"}

def make_tasks():
    tasks, fixes = [], {}
    for r in range(3):
        for i in range(10):
            tid = f"r{r}-{i}"
            tasks.append(Task(tid, f"o/r{r}", "c", "issue", "patch"))
            fixes[tid] = set() if i == 0 else ({f"f{j}" for j in range(6)} if i == 1 else {"f"})
    return tasks, fixes

def test_splits_are_stratified_disjoint_and_deterministic():
    tasks, fixes = make_tasks()
    sel = select_tasks(tasks, fixes, SIZES, seed=0)
    assert Counter(t.repo for t in sel.test) == {"o/r0": 4, "o/r1": 4, "o/r2": 4}
    for part in (sel.dev, sel.reserve_a, sel.reserve_b):
        assert Counter(t.repo for t in part) == {"o/r0": 1, "o/r1": 1, "o/r2": 1}
    ids = [t.instance_id for part in (sel.dev, sel.test, sel.reserve_a, sel.reserve_b) for t in part]
    assert len(ids) == len(set(ids)) == 21
    assert {t.instance_id for t in sel.excluded} == {"r0-0", "r0-1", "r1-0", "r1-1", "r2-0", "r2-1"}
    assert select_tasks(tasks, fixes, SIZES, seed=0) == sel

def test_subsample_is_stratified_and_deterministic():
    tasks, fixes = make_tasks()
    test = select_tasks(tasks, fixes, SIZES, seed=0).test
    sub = subsample(test, 6, seed=0)
    assert Counter(t.repo for t in sub) == {"o/r0": 2, "o/r1": 2, "o/r2": 2}
    assert subsample(test, 6, seed=0) == sub

def test_write_selection_hashes(tmp_path):
    tasks, fixes = make_tasks()
    write_selection(select_tasks(tasks, fixes, SIZES, seed=0), tmp_path)
    digest = hashlib.sha256((tmp_path / "test.jsonl").read_bytes()).hexdigest()
    assert f"{digest}  test.jsonl" in (tmp_path / "SHA256SUMS").read_text()

# Controller ruling: a line at F's level (here a new def) closes F, so the body of a function
# appended right after F does not count for F.

def test_new_function_is_not_a_fix_function():
    assert fix_functions(patch("new_function.diff"), sources("shop/pricing.py")) == set()

# Beyond the plan's tests: removed lines, methods and class attributes (Review Focus 1), the
# base-commit path of a renamed file, files that are new, not *.py, missing from sources or
# unparsable, blank lines after a function, the bounds of eligible, allocate's rest and deficit
# rules, seed versus task order, all files of write_selection.

METHOD_BODY = """\
diff --git a/shop/service.py b/shop/service.py
--- a/shop/service.py
+++ b/shop/service.py
@@ -5,3 +5,4 @@ class OrderService:
     def place(self, items, code=None):
+        items = list(items)
         total = compute_total(items, code)
         return save_order(items, total)
"""

CLASS_ATTRIBUTES = """\
diff --git a/shop/service.py b/shop/service.py
--- a/shop/service.py
+++ b/shop/service.py
@@ -4,4 +4,7 @@ from shop.repo import save_order
 class OrderService:
+    currency = "EUR"
+
     def place(self, items, code=None):
         total = compute_total(items, code)
         return save_order(items, total)
+    tax_rate = 0.19
"""

RENAMED = """\
diff --git a/shop/repo.py b/shop/storage.py
similarity index 71%
rename from shop/repo.py
rename to shop/storage.py
--- a/shop/repo.py
+++ b/shop/storage.py
@@ -1,2 +1,3 @@
 def save_order(items, total):
+    assert total >= 0
     return {"items": items, "total": total}
"""

NEW_STUB_AND_BROKEN = """\
diff --git a/shop/extra.py b/shop/extra.py
new file mode 100644
--- /dev/null
+++ b/shop/extra.py
@@ -0,0 +1,2 @@
+def extra():
+    pass
diff --git a/shop/pricing.pyi b/shop/pricing.pyi
--- a/shop/pricing.pyi
+++ b/shop/pricing.pyi
@@ -1 +1 @@
-def apply_discount(total, code): ...
+def apply_discount(total: float, code: str) -> float: ...
diff --git a/shop/broken.py b/shop/broken.py
--- a/shop/broken.py
+++ b/shop/broken.py
@@ -1,2 +1,2 @@
-def oops(:
+def oops():
     pass
"""

BOX = """\
class Box:
    @property
    def size(self):
        return self._size

    def grow(self):
        self.check()
        self._size += 1

    @size.setter
    def size(self, value):
        self._size = value
"""

BOX_REMOVED_LINE = """\
diff --git a/box.py b/box.py
--- a/box.py
+++ b/box.py
@@ -6,3 +6,2 @@ class Box:
     def grow(self):
-        self.check()
         self._size += 1
"""

def test_removed_line_counts_for_the_innermost_function():
    # Box.size spans getter and setter, lines 2 to 12, so it contains Box.grow.
    assert fix_functions(BOX_REMOVED_LINE, {"box.py": BOX}) == {"box.py::Box.grow"}

def test_added_line_in_a_method_counts_for_the_method():
    assert fix_functions(METHOD_BODY, sources("shop/service.py")) == {"shop/service.py::OrderService.place"}

def test_class_attributes_have_no_fix_function():
    # tax_rate follows the method's last line, indented like the method's def line.
    assert fix_functions(CLASS_ATTRIBUTES, sources("shop/service.py")) == set()

def test_a_renamed_file_keeps_its_path_at_the_base_commit():
    assert touched_files(RENAMED) == {"shop/repo.py"}
    assert fix_functions(RENAMED, sources("shop/repo.py")) == {"shop/repo.py::save_order"}

def test_only_existing_parsable_py_files_in_sources_count():
    diff = NEW_STUB_AND_BROKEN + patch("discount.diff") + patch("inside_body.diff")
    srcs = {**sources("shop/broken.py", "shop/repo.py"),  # no entry for shop/pricing.py
            "shop/extra.py": "def extra():\n    pass\n",  # new file: skipped even with an entry
            "shop/pricing.pyi": "def apply_discount(total, code): ...\n"}  # stubs are not in the graph
    assert touched_files(diff) == {"shop/pricing.pyi", "shop/broken.py", "shop/pricing.py", "shop/repo.py"}
    assert fix_functions(diff, srcs) == {"shop/repo.py::save_order"}

# A function's lines end with its last statement, so the blank line after it lies in no function.
# Git's default diff writes that blank line as context before lines appended to the function. Like
# Python's tokenizer, the rules skip blank lines: they neither open nor close a block. The patches
# are git 2.53's output without index lines; \x20 is the single space git writes on a blank line.

CHECKS = """\
def validate(x):
    if x < 0:
        raise ValueError("negative")


def other():
    pass
"""

CONFIG = """\
class Config:
    def __init__(self, path):
        self.path = path
        self.values = {}

    def get(self, key):
        return self.values[key]
"""

APPENDED = """\
diff --git a/checks.py b/checks.py
--- a/checks.py
+++ b/checks.py
@@ -2,6 +2,9 @@ def validate(x):
     if x < 0:
         raise ValueError("negative")
\x20
+    if x > 100:
+        raise ValueError("too large")
+
\x20
 def other():
     pass
diff --git a/conf.py b/conf.py
--- a/conf.py
+++ b/conf.py
@@ -3,5 +3,8 @@ class Config:
         self.path = path
         self.values = {}
\x20
+        if path.endswith(".toml"):
+            self.load_toml()
+
     def get(self, key):
         return self.values[key]
"""

NEW_FUNCTION = """\
diff --git a/checks.py b/checks.py
--- a/checks.py
+++ b/checks.py
@@ -3,5 +3,9 @@ def validate(x):
         raise ValueError("negative")
\x20
\x20
+def normalize(code):
+    return code.upper()
+
+
 def other():
     pass
"""

# Without a blank line before the new def, git puts the old blank line into the new function.
NEW_FUNCTION_AROUND_A_BLANK_LINE = """\
diff --git a/checks.py b/checks.py
--- a/checks.py
+++ b/checks.py
@@ -1,7 +1,9 @@
 def validate(x):
     if x < 0:
         raise ValueError("negative")
+def normalize(code):
\x20
+    return code.upper()
\x20
 def other():
     pass
"""

def test_lines_appended_after_a_blank_line_count_for_the_function():
    assert fix_functions(APPENDED, {"checks.py": CHECKS, "conf.py": CONFIG}) == {
        "checks.py::validate", "conf.py::Config.__init__"}

def test_a_new_function_after_a_blank_line_is_not_a_fix_function():
    # validate stays F across the blank lines until the new def closes it ...
    assert fix_functions(NEW_FUNCTION, {"checks.py": CHECKS}) == set()
    # ... and a blank line after the new def does not reopen it.
    assert fix_functions(NEW_FUNCTION_AROUND_A_BLANK_LINE, {"checks.py": CHECKS}) == set()

# Ruling 33: comment-only lines, like blank lines, neither open nor close F. Python ignores them for block
# structure, so a comment at column 0 inside a body, or one after F's last statement, does not end F.

ADDED_COMMENT_AT_COLUMN_0 = """\
diff --git a/checks.py b/checks.py
--- a/checks.py
+++ b/checks.py
@@ -1,6 +1,9 @@
 def validate(x):
     if x < 0:
         raise ValueError("negative")
+# Check the upper bound as well.
+    if x > 100:
+        raise ValueError("too large")
\x20
\x20
 def other():
"""

CONFIG_WITH_COMMENT = """\
class Config:
    def __init__(self, path):
        self.path = path
        self.values = {}
        # values are filled lazily

    def get(self, key):
        return self.values[key]
"""

AFTER_A_TRAILING_COMMENT = """\
diff --git a/conf.py b/conf.py
--- a/conf.py
+++ b/conf.py
@@ -3,6 +3,8 @@ class Config:
         self.path = path
         self.values = {}
         # values are filled lazily
+        if path.endswith(".toml"):
+            self.load_toml()
\x20
     def get(self, key):
         return self.values[key]
"""

# The same block in place of the trailing comment: a removed comment-only line does not close F either.
FOR_A_TRAILING_COMMENT = """\
diff --git a/conf.py b/conf.py
--- a/conf.py
+++ b/conf.py
@@ -2,7 +2,8 @@ class Config:
     def __init__(self, path):
         self.path = path
         self.values = {}
-        # values are filled lazily
+        if path.endswith(".toml"):
+            self.load_toml()
\x20
     def get(self, key):
         return self.values[key]
"""

COMMENTED_NEW_FUNCTION = """\
diff --git a/checks.py b/checks.py
--- a/checks.py
+++ b/checks.py
@@ -1,6 +1,9 @@
 def validate(x):
     if x < 0:
         raise ValueError("negative")
+# Codes are upper case.
+def normalize(code):
+    return code.upper()
\x20
\x20
 def other():
"""

def test_an_added_comment_at_column_0_does_not_close_the_function():
    assert fix_functions(ADDED_COMMENT_AT_COLUMN_0, {"checks.py": CHECKS}) == {"checks.py::validate"}

def test_lines_appended_after_a_trailing_comment_count_for_the_function():
    for diff in (AFTER_A_TRAILING_COMMENT, FOR_A_TRAILING_COMMENT):
        assert fix_functions(diff, {"conf.py": CONFIG_WITH_COMMENT}) == {"conf.py::Config.__init__"}

def test_a_comment_before_a_new_function_does_not_make_it_a_fix_function():
    assert fix_functions(COMMENTED_NEW_FUNCTION, {"checks.py": CHECKS}) == set()

# Ruling 38 (amends Ruling 33): a comment-only line opens F only while no F is open, and never closes or switches F.
# So a hunk whose leading context lines are comments inside F still gives the lines inserted after them to F.

WRITER = """\
class SQLDispatcher:
    def write(self, df, table):
        self.check(df)
        # Write in chunks: a single INSERT of a large frame
        # exceeds the statement size of some databases, and
        # the chunk size below suits all supported backends.
        return self.flush(df, table)
"""

AFTER_COMMENT_CONTEXT = """\
diff --git a/sql.py b/sql.py
--- a/sql.py
+++ b/sql.py
@@ -4,4 +4,6 @@ class SQLDispatcher:
         # Write in chunks: a single INSERT of a large frame
         # exceeds the statement size of some databases, and
         # the chunk size below suits all supported backends.
+        if df.empty:
+            return None
         return self.flush(df, table)
"""

def test_lines_inserted_after_comment_context_inside_a_function_count_for_it():
    assert fix_functions(AFTER_COMMENT_CONTEXT, {"sql.py": WRITER}) == {"sql.py::SQLDispatcher.write"}

def test_eligible_means_one_to_five_fix_functions():
    assert [eligible({f"f{j}" for j in range(k)}) for k in (0, 1, 5, 6)] == [False, True, True, False]

def pool(**sizes):
    return {repo: [Task(f"{repo}-{i}", repo, "c", "issue", "patch") for i in range(k)]
            for repo, k in sizes.items()}

def test_allocate_gives_the_rest_to_the_largest_repos_and_deficits_round_robin():
    assert allocate(pool(a=4, b=6, c=6), 5) == {"a": 1, "b": 2, "c": 2}
    assert allocate(pool(a=6, b=6, c=5), 4) == {"a": 2, "b": 1, "c": 1}  # tie: by name
    # Quota 3, the rest to c, d and b. a and b lack 3 in all, given alphabetically to c, d, c.
    assert allocate(pool(a=1, b=3, c=9, d=9), 15) == {"a": 1, "b": 3, "c": 6, "d": 5}

def test_allocate_rejects_more_than_available():
    with pytest.raises(ValueError, match="Kann nicht 4 von 3 verfügbaren Aufgaben ziehen"):
        allocate(pool(a=1, b=2), 4)

def test_splits_draw_in_turn_until_a_small_repo_runs_out():
    tasks = [task for repo_tasks in pool(a=2, b=10).values() for task in repo_tasks]
    sel = select_tasks(tasks, {task.instance_id: {"f"} for task in tasks},
                       {"dev": 2, "test": 4, "reserve_a": 2, "reserve_b": 2})
    counts = [Counter(t.repo for t in part) for part in (sel.dev, sel.test, sel.reserve_a, sel.reserve_b)]
    assert counts == [{"a": 1, "b": 1}, {"a": 1, "b": 3}, {"b": 2}, {"b": 2}]

def test_selection_depends_on_the_seed_not_on_the_task_order():
    tasks, fixes = make_tasks()
    sel = select_tasks(tasks, fixes, SIZES, seed=0)
    assert select_tasks(tasks[::-1], fixes, SIZES, seed=0) == sel
    assert select_tasks(tasks, fixes, SIZES, seed=1).test != sel.test

def test_write_selection_writes_every_list_and_its_sum(tmp_path):
    tasks, fixes = make_tasks()
    sel = select_tasks(tasks, fixes, SIZES, seed=0)
    out = tmp_path / "phase0"  # does not exist yet
    write_selection(sel, out)
    names = ["dev", "excluded", "reserve_a", "reserve_b", "test"]  # the order of sha256sum *.jsonl
    for name in names:
        assert load_tasks_jsonl(out / f"{name}.jsonl") == getattr(sel, name)
    digests = [hashlib.sha256((out / f"{name}.jsonl").read_bytes()).hexdigest() for name in names]
    expected = "".join(f"{digest}  {name}.jsonl\n" for digest, name in zip(digests, names))
    assert (out / "SHA256SUMS").read_text() == expected
