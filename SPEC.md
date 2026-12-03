# MoveYoNode — Specification

A Blender 5.3 add-on (`move_yo_node`, UI name "Move yo' Node") for moving and
renaming node groups across a hierarchy of `.blend` files without breaking the
links between them. Package: `src/move_yo_node/`.

Blender has no API to relocate a datablock between files. Every operation here
is therefore implemented as: edit the current session, then rewrite the
affected files from throwaway `blender --background --factory-startup`
subprocesses driven by Blender Asset Tracer (BAT) reads of the bytes on disk.

---

## 1. Model

A **project** is one folder of level files named `<prefix> <suffix> <n>.blend`
(`SP Level 0.blend`, `SP Level 1.blend`, …). Folder, prefix and suffix are
add-on preferences; an empty folder means the folder of the open `.blend`.

**Level rule.** Level 0 holds primitives. A group must be stored strictly above
every group it uses; a file at level *n* may only link groups stored below *n*.

```
SP Level 0.blend   BaseGroup, LeafGroup        (no dependencies)
SP Level 1.blend   MidGroup     -> links BaseGroup
SP Level 2.blend   TopGroup     -> links MidGroup
SP Level 3.blend   SceneGroup   -> links TopGroup
```

A **home** is the one file that stores a group as a local datablock. Every other
file that uses the group links it from that home.

**Anatomy, and the two things that are easy to get wrong:**

* A linked group is not an `NT` block in the referencing file. Only the `LI`
  library block is there. "Does this file use group X" must be answered by
  following the library chain, never by looking for the group's `NT` block.
* A group's level is `-1` when it is local, and the level of its library when it
  is linked. A group's *required* level is `max(level of each group it uses)+1`.
  Every dependency must already be stored in a level file: a dependency that is
  still local, or linked from a file whose name carries no level, makes the
  required level unknowable, so it is refused rather than counted as level 0.

---

## 2. Invariants

Every operation must leave the project satisfying all of these.

1. **One home.** A group is stored in exactly one file. A move removes it from
   the old home, never copies it.
2. **Level rule.** After a move, the group's new level is strictly above every
   dependency, and no file links a group stored above it. A move whose target
   level is not strictly above every dependency — or whose dependency has no
   level yet — is refused, not attempted.
3. **Every user follows.** After a move or rename, *every* file that references
   the group resolves it, whatever its level — a file below or beside the
   group can still link it. Filtering by level is the bug this rule exists to
   prevent.
4. **Load before remove.** The replacement is linked before the stale datablock
   is touched, and users are remapped while it is still alive. Removing first
   frees the tree under group nodes that still point at it, which loses the
   users and raises `StructRNA ... has been removed`.
5. **No silent duplicate.** Storing a group where it already lives is refused,
   not performed.
6. **No dragged dependencies.** Linking a group also pulls in the groups it
   uses. Only the named group ends up stored in the target. This is checked
   twice: the level guard refuses a group whose dependencies are not stored
   below the target, and the appending subprocess refuses to save when a group
   other than the moved one became local, because appending copies every
   dependency that is still local in the source.
7. **Unreadable is not skippable.** A `.blend` that BAT cannot parse is treated
   as a possible user and included in the rewrite, never silently dropped.
8. **Failures are reported, not swallowed.** A subprocess reports success
   through a marker line; absence of the marker is a failure.

---

## 3. User-facing features

Only what someone runs from Blender. Each row is an operator (or the
preferences panel) plus the test module covering it.

| # | The user wants to | Entry point | Tests |
|---|---|---|---|
| 3.1 | Point the add-on at a project folder and file naming | Preferences, `Edit > Preferences > Add-ons > Move yo' Node` | `test_levels` |
| 3.2 | Move the selected group into another level file | `node.myn_move_node_group` | `test_move` |
| 3.3 | Rename the selected group across the whole project | `node.myn_rename_node_group` | `test_rename` |
| 3.4 | Find which groups use the selected group on a given socket | `nodes.myn_find_nodegroup_socket_users` | `test_find_users` |
| 3.5 | Rename modifiers after the group they use | `object.myn_rename_gn_modifiers_to_group_name` | `test_modifiers` |
| 3.6 | See where a group is stored and who links it | `node.myn_node_group_report` | `test_report` |
| 3.7 | Drop a node for every local Geometry Nodes group | `node.add_local_geometry_node_groups` | none |
| 3.8 | Empty the open file of its node groups into the node library, and repoint the files that used them through it | `node.myn_migrate_file_to_lib` | `test_migration` |

What the user actually observes:

* **Move** proposes the level the group's dependencies allow and lets them
  change it before confirming. A target below that level is refused with
  `needs level <n> or above`, and a group whose dependency is not stored in a
  level file yet is refused with `'<dep>' must be sent to a lower level first`;
  in both cases no file is written and the group stays home. Otherwise the group
  leaves its old file still linked to everything it uses, the current file
  is reloaded from disk, and Blender's undo does not cover the other files —
  the work already happened on disk when the operator returns.
* **Rename** renames in the stored file, then in every file that links it.
* **Find socket users** prints a report and, in the GUI, opens a pinned
  Geometry Node editor per connected parent group. It opens nothing in
  `--background`.
* **Report** writes to the system console and to a
  `BAT_NodeGroup_Report_<name>` text datablock: per file, local vs linked and
  from where, flagging duplicate names, local/linked collisions and similar
  names.
* **Move** and **rename** take seconds per rewritten file; the cursor switches
  to `WAIT` while they run.

### 3.8 The transition to a single node library

The level hierarchy is being replaced by one library file,
`<prefix> NodeLib.blend`, meant to store every group, with every other file
linking from it. `node.myn_migrate_file_to_lib` is that one-way step, run once
per file:

* It moves **every** node group the open file stores — geometry, shader,
  compositor — and leaves the file linking them back. Objects, materials and
  scenes stay where they are. Links and sub-links keep resolving: a group keeps
  using whatever it used, wherever that lives.
* The library is written **before** the file is emptied, so a failure in the
  second stage leaves the groups in both files instead of losing the only copy.
* A second run on a converted file does nothing, and a file with no local group
  does not create an empty library.
* A name the library already uses stops the run before anything is written, with
  the names listed: two datablocks under one name is what a single library
  cannot hold, and the library's copy is not known to be the same group. One
  case is not a clash — a group the library *links from the file being
  converted* is that same group, so the local copy takes the link's place. That
  is what makes the order of the conversion free.
* A group whose child the library already stores keeps that child. The file
  being converted can only reach it through a link *into the library*, and a
  `.blend` cannot link a datablock from itself, so the copy arrives with the
  group node's child dropped to `None` — with `link=False` and with `link=True`
  alike, and `make_local` does not bring it back. The links that touched that
  node go with it, because a group node without a tree has no sockets: the
  child comes back pointing at nothing, floating in a tree it no longer wires.
  The names are the only thing that survives, so the source records them, and
  the copy's links, by node and socket identifier, before the library is
  opened; the copies are re-pointed at the library's own datablock and their
  noodles are made again. A link that ends on a **Viewer** is left out of both:
  a Viewer's sockets belong to the node editor, which builds them on demand and
  rebuilds what it shows, and Blender refuses to have them added through the
  API, so neither restoring nor reporting one is possible. A name or a socket
  that resolves nowhere stops the run before anything is written. Converting a
  level file after the one below it has been converted is exactly this case.
* Restoring that child resets the node: assigning the tree rebuilds the node's
  sockets from the child's interface, so every input value the user typed comes
  back at its default — a menu selection falls back to the first item, a float to
  zero. The values are therefore recorded with the names and the links, and put
  back onto the sockets carrying the same identifier once the child returns. A
  socket is carried only if it holds a value of its own: numbers, text, menu
  identifiers and the short float vectors (vector, colour, rotation). A geometry
  or virtual socket holds nothing, and an ID socket points at a datablock of the
  file being emptied, which the library cannot hold. A value the copy
  cannot take stops the run the same way a missing socket does. The other paths
  that re-point a group — the append, `user_remap` in either stage, and the
  follower pass — carry the datablock whole and keep its values.
* A **multi-input** socket keeps the order it displays. A socket like Join
  Geometry's stacks its links in the order of `NodeLink.multi_input_sort_id`,
  and `links.new()` hands a new link the current link count while the links that
  survived the transfer keep the id they had — so the noodles made again after
  a restored child land after every survivor, and the stack comes back
  rearranged. The source records, per multi-input socket holding links, the tail
  node and socket identifier in sort order; the copies compare that order with
  the one they arrived with and, when the two differ, empty the socket and make
  its links again in the recorded order. Emptying is what makes it work:
  `multi_input_sort_id` is read-only, and only `NodeLink.swap_multi_input_sort_id`
  exchanges two of them, which cannot express an arbitrary permutation without
  shuffling and reading back. A socket whose order already matches is left
  alone, so nothing is churned, and one that cannot be filled the same way stops
  the run before the library is written.
* The files that used those groups *through* the converted file are repointed
  at the library once both stages have succeeded. The list is gathered before
  the run, while the source still stores the names. Only files that link a
  group **from** the converted file are rewritten: one that keeps its own copy
  of the name, or links it from a third file, is skipped and reported, because
  that datablock is not known to be the group that moved. Each follower is
  opened and saved **once**, whatever the number of groups it takes over — the
  cost of the pass follows the number of files, never the number of groups.
* A file that stores one group named after another — `Dup` beside `Dup.001` — is
  refused before anything is written, with the pairs listed. The store stage
  merges the copies an append drags in by matching the moved group's name
  against a trailing number, so `Dup.001` and a copy of `Dup` uniquified to
  `Dup.002` are indistinguishable: one of the two is dropped as a stray and the
  run then works on a tree Blender already freed. See §7.6.
* No level is consulted. The level operators keep working on unconverted files
  until the last one has been migrated.

---

## 4. Internals

Supporting machinery. No user ever calls these directly; they exist so the
operators in section 3 obey section 2.

| Area | API | Notes |
|---|---|---|
| Level math | `find_level_from_path`, `dependency_level`, `node_group_level`, `get_level_from_ng`, `resolve_library_path` | Number in a file name; the level of one dependency, raising `ValueError` when it has none; required level of a group; current level of a group; the file a group is stored in, `None` when that is the session file |
| Discovery | `level_files`, `all_blend_files` | Level files sorted by level; the `.blend` set to scan |
| Reading a file | `fast_scan.read_summary` | Streams one `.blend` and returns the `NT` names it stores plus the `LI` paths it links, with no temporary copy. `None` means "read this one with BAT": unknown magic, truncated file, unrecognised DNA, missing decompressor. A file it cannot read is never reported as empty |
| Reference index | `group_references`, `referencing_files`, `candidate_files`, `_file_index`, `_load_index`, `_save_index` | One pass over the folder giving `group name -> files`, plus an `UNREADABLE` key. Each file's contribution is cached on its `(mtime, size)`, so only files that changed are read again; the cache is also written to the temp folder, so a new session does not start over. `candidate_files` drops the files that cannot link the group at all |
| File inspection (BAT) | `bat_utils`: `strip_id_code`, `local_node_group_name`, `library_filepath`, `node_groups_in_blend`, `libraries_in_blend` | Reads `NT`/`LI` blocks; the directory entry is stored with a two-letter code, so a name must be stripped before comparing; `library_filepath` must read `(b"id", b"lib")` because `bNodeTree` has no top-level `lib` |
| Settings indirection | `preferences.settings()` -> `Settings` | Dataclass mirroring the registered `AddonPreferences`, and the source of truth when the add-on is not enabled; RNA structs cannot be instantiated outside the registry |
| Background rewriting | `_blender_command`, `_run_blender_script`, `_move_group_script`, `_rename_group_script`, `_remap_script`, `_run_in_parallel`, `_script_succeeded` | Generated scripts, one per rewrite task, split across worker processes: one per core up to eight, chunks balanced by file size |
| Analysis / GUI split | `find_users` (pure), `open_pinned_windows` (GUI only) | Keeps the socket analysis usable in `--background` |

Reading a project is the part of a move that the user waits for, and BAT is
the wrong tool for it: it decompresses each file into a temporary copy before
it can read anything, so indexing a few hundred megabytes writes them back out.
`fast_scan` streams the file instead and keeps only the `NT` and `LI` payloads,
decoding the names through the DNA layout it caches per build. BAT stays as the
fallback, so the two agree by construction and a file the fast path does not
understand is read the slow way rather than reported as storing nothing.

The index in front of it has three layers of reuse. Reading a file is
cached on its `(mtime, size)`, so the second operation of a session pays for
almost nothing. The cache is written to the temp folder, keyed on a hash of the
project folder, so a new session does not start by reading everything again; an
entry is taken over only when its `(mtime, size)` still match, and any anomaly
in the saved file drops the whole index, because rebuilding it costs one scan
while trusting a broken one costs correctness. Files are read on a thread pool
— decompression releases the interpreter — and `candidate_files` skips the files
that cannot link the group at all: a file below the group's own level is not
read, while a file whose name carries no level is always kept.

Every link is created with `relative=True`, so a project folder can be moved
without breaking anything.

Background work always runs on `preferences.blender_binary()`, i.e.
`bpy.app.binary_path` — the binary the session itself runs on. It is not a
preference: a subprocess from another build would rewrite files with a version
the session cannot reliably read back.

`move_ng_to_level_file` is one path for both the local and the linked case: it
resolves the group's home, refuses when the target is that home, refuses when
`node_group_level` says the target is too low or cannot be computed, then runs
`_move_group_script`, which appends the group to the target and then has the
old home hand its users over to a link and drop its copy. Both stages share one
process, because a Blender startup is a real cost and it is the order of the
steps that protects the data. The group exists twice between the two saves, so
a failure in the second stage leaves both copies on disk rather than losing the
only one.

Appending is not neutral: the appended tree arrives with every dependency that
is still local in the source copied alongside it, which would give those groups
a second home at the wrong level. The appending stage therefore records the
local group names before the load, then compares after it, and skips the save
when any name other than the moved group's appeared.

Both operations look their targets up in `group_references()` rather than
re-reading files per check, and collect the followers *before* touching disk —
after the move the old paths no longer answer. `remap_in_followers` and
`remap_name_in_files` are the shared rewrite passes; `previous_file` /
`parent_file` tell them which link is stale.

A group's home never uses its own group (the level rule forbids it), so after a
move the home usually has nothing to link and the dropped link is the correct
outcome. The link-back step exists for the files that do have users.

---

## 5. Code map

```
src/move_yo_node/__init__.py       level logic, operators, subprocess scripts, reference index
src/move_yo_node/preferences.py    Settings dataclass + AddonPreferences
src/move_yo_node/fast_scan.py     streaming .blend reader behind the reference index
src/move_yo_node/bat_utils.py      thin wrappers over blender_asset_tracer
src/move_yo_node/node_report.py    per-file report and its operator
src/move_yo_node/migration.py      transition to the single node library, followers included
src/move_yo_node/wheels/           bundled BAT wheel, declared by blender_manifest.toml
tests/                             test package: MynTestCase, fixtures, test_*.py
run_tests.py                       launches the suite inside Blender
```

---

## 6. Testing

```
MYN_BLENDER=<blender 5.3 executable> python run_tests.py              # everything
MYN_BLENDER=<blender 5.3 executable> python run_tests.py test_move    # one module
MYN_BLENDER=<blender 5.3 executable> python run_tests.py -v           # verbose
```

Tests import `bpy`, so they run inside Blender, launched with `--background
--factory-startup --python-exit-code 1`. Blender comes from `MYN_BLENDER`; the
runner exits with status 2 when it is unset and never searches the filesystem
for it. The suite is the `tests` package
at the repo root — `MynTestCase` in `tests/__init__.py`, fixtures generated by
`tests/build_fixtures.py`, no `.blend` committed. `MynTestCase` builds a fresh
four-level hierarchy in a temporary directory per test and points the
preferences at it. Assertions about results are made against the bytes on disk
via BAT, not against the session, because a move happens in another process.
Tests about the transition set `build_levels = False` and build a scene/library
pair of their own.

This document asserts nothing about the current pass rate. Run the suite.

---

## 7. Known problems

1. **Multi-file edits are not atomic.** Files are rewritten one subprocess at a
   time. A failure part-way (disk full, a file locked by another application)
   leaves the project at the state reached so far; there is no rollback.
2. **Blender's undo does not cover it.** The disk work is finished by the time
   an operator returns, so `Ctrl+Z` cannot restore a move or a rename.
3. **The user's other Blender sessions are not consulted.** Blender does not
   lock `.blend` files. Saving from a session opened before a move overwrites
   the rewritten file with the pre-move links.
4. **The index trusts `(mtime, size)`.** An edit that leaves a file's size and
   modification time unchanged — an in-place byte patch with the timestamp
   restored — is not noticed, and the cached links are used. Importing a
   `.blend` normally changes both.
5. **A group that leaves a file it never used leaves nothing behind.** In a
   well-formed project a home never uses its own group, so a move out of it
   removes every trace — if that file held nothing else, it stays as an empty
   level file.
6. **The transition refuses files whose group names collide by suffix.** The
   store stage of the migration merges the dependency copies an append drags in
   by matching the moved group's name plus an optional trailing number, because
   Blender uniquifies copies that way. When the file being converted already
   stores `Dup` and `Dup.001`, the copy of `Dup` arrives as `Dup.002` and falls
   inside `Dup`'s pattern, so the canonical `Dup.001` can be dropped as a stray
   and the next line touch a freed tree: `StructRNA ... has been removed`.
   Rather than guess which copy is which, the run stops before writing anything
   and asks for one of the names to change. A provenance-based merge (tagging
   the copies this run created instead of pattern-matching names) would remove
   the refusal; it is not implemented.
