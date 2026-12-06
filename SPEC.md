# MoveYoNode — Specification

A Blender 5.3 add-on (`move_yo_node`, UI name "Move yo' Node") for moving and
renaming node groups across the `.blend` files of a project without breaking the
links between them. Package: `src/move_yo_node/`.

Blender has no API to relocate a datablock between files: every operation edits
the current session, then rewrites the files from throwaway `blender --background
--factory-startup` subprocesses driving Blender Asset Tracer (BAT) reads.

## 1. Model

A **project** is one folder of `.blend` files named `<prefix> <name>.blend`.
Folder and prefix are add-on preferences; an empty folder means the folder of the
open `.blend`. One file is special: the **node library**,
`<prefix> NodeLib.blend`, is meant to store every node group of the project;
every other file links the groups it uses from there.

```
SP NodeLib.blend    BaseGroup, LeafGroup, MidGroup, TopGroup
                    TopGroup  -> uses MidGroup
                    MidGroup  -> uses BaseGroup
```

The library is self-contained: a group node inside a stored group points at a
group the library stores too, so a file that links `TopGroup` gets the whole
chain. Nothing else lives there — no objects, no materials.

A **home** is the one file that stores a group as a local datablock; every other
file that uses it links it from there.

**Anatomy:** a linked group is not an `NT` block in the referencing file, only the
`LI` library block is, so "does this file use group X" follows the library chain. A
group's home is the library it is linked from, the open file when it is local; a
group node's child has a home of its own, and a move must preserve it, since the
library links nothing and anything the moved group pulls along stays there.

## 2. Invariants

Every operation must leave the project satisfying all of these.

1. **One home.** A group is stored in exactly one file: a move removes it from the
   old home and never copies it, and refuses to store it where it already lives.
2. **The library stores groups, never copies of what they use.** An append copies
   every dependency still local in the source, so a moved group whose child lives
   nowhere but the file being emptied would give it a second home. That move, and
   one whose child points at nothing or at a group no file stores, is refused; a
   child the library already stores is left pointing at it.
3. **Every user follows.** After a move or rename, *every* file that references
   the group resolves it — wherever it lives and whatever its name. Skipping a
   file because it is not the library is the bug this rule exists to prevent.
4. **Load before remove.** The replacement is linked before the stale datablock is
   touched, and users are remapped while it is alive: removing first frees the tree
   under group nodes that point at it, losing them, `StructRNA ... has been removed`.
5. **No dragged dependencies.** Linking a group also pulls in the groups it uses;
   only the named group ends up stored in the target. The appending subprocess
   refuses to save when a group other than the moved one became local.
6. **Unreadable is not skippable.** A `.blend` BAT cannot parse counts as a possible
   user and joins the rewrite, never dropped silently.
7. **Failures are reported, not swallowed.** A subprocess reports success through
   a marker line; absence of the marker is a failure.

## 3. User-facing features

Only what someone runs from Blender. Each row is an operator (or the
preferences panel) plus the test module covering it.

| # | The user wants to | Entry point | Tests |
|---|---|---|---|
| 3.1 | Point the add-on at a project folder and file prefix | Preferences, `Edit > Preferences > Add-ons > Move yo' Node` | `test_preferences` |
| 3.2 | Move the selected group into the node library | `node.myn_move_node_group` | `test_move` |
| 3.3 | Rename the selected group across the whole project | `node.myn_rename_node_group` | `test_rename` |
| 3.4 | Find which groups use the selected group on a given socket | `nodes.myn_find_nodegroup_socket_users` | `test_find_users` |
| 3.5 | Rename modifiers after the group they use | `object.myn_rename_gn_modifiers_to_group_name` | `test_modifiers` |
| 3.6 | See where a group is stored and who links it | `node.myn_node_group_report` | `test_report` |
| 3.7 | Drop a node for every local Geometry Nodes group | `node.add_local_geometry_node_groups` | none |
| 3.8 | Empty the open file of its node groups into the node library, and repoint the files that used them through it | `node.myn_migrate_file_to_lib` | `test_migration` |
| 3.9 | Push the selected group into the node library, replacing the group already stored under that name when asked | `node.myn_push_node_group` | `test_push` |
| 3.10 | Run every operator from one panel in the node editor | Node editor sidebar, `MYN` tab (`ui.py`) | none |

What the user actually observes:

* **Move** takes the group used by the selected group node and stores it in
  `<prefix> NodeLib.blend`. A group already living there is refused, as is one
  holding a group node whose child no file stores (`'<node>' uses '<child>',
  which is not stored in any file`) or a child pointer to nothing (`'<node>'
  points at no group`); no file is written and the group stays home. Otherwise
  the group leaves its old file, which ends up linking it, and every file that
  referenced it is repointed. The session follows what the subprocesses wrote;
  undo does not cover it (§7.2).
* **Rename** renames in the stored file, then in every file that links it.
* **Find socket users** prints a report and, in the GUI, opens a pinned Geometry
  Node editor per connected parent group; it opens nothing in `--background`.
* **Report** writes its findings into a comment node labelled `MYN Report`,
  placed to the right of the selected group node and top-aligned with it. The
  text is Markdown, which the comment node renders: a title naming the group
  and the number of files scanned, then a heading per file that says something
  about it — files with no finding are left out — carrying one bullet per copy
  found, tagged `exact` or `similar` and `local` or `linked`, with the group
  name quoted when it differs, and `current session` on the open file's line.
  An unreadable file is an `error` bullet. A `Summary` closes it with the
  number of linked and similar copies. Running it again rewrites that same
  comment instead of adding another. Only width is set: the height follows the
  text, and the background keeps Blender's default.
* **Move** and **rename** take seconds per rewritten file; the cursor switches
  to `WAIT` while they run.
* **Push** asks first: a small dialog names the group, the file it leaves and the
  library it enters, and carries the **Overwrite** tick whether or not the library
  already stores the name (§3.9).
* **The panel** draws every operator of this section under the node editor's
  `MYN` sidebar tab, each as a button labelled for the sidebar rather than with
  the operator's search-menu name: `Move to Lib`, `Rename`, `Push to Lib…`,
  `Socket Users`, `Report`, then `Migrate File`, `Add Local Groups`, `Rename
  Modifiers`, an ellipsis marking the ones that open a dialog. A button runs the
  same `poll` and `invoke` the search menu does. The five that read the selected
  group node are greyed out while none is selected, where the operator alone
  would report `Select a group node first` after the click (§3.10).

### 3.8 The transition to a single node library

The library is meant to store every group, with every other file linking from
it. `node.myn_migrate_file_to_lib` is the one-way step from the older layout,
run once per file:

* It moves **every** node group the open file stores — geometry, shader,
  compositor — and leaves the file linking them back; objects, materials and
  scenes stay, and each group keeps whatever it used, wherever that lives. The
  library is written **before** the file is emptied, so a failure in the second
  stage leaves the groups in both files; a second run does nothing, and a file
  with no local group creates no empty library.
* A name the library already uses stops the run before anything is written, with
  the names listed: one library cannot hold two datablocks under one name, and its
  copy is not known to be the same group. A group the library *links from the file
  being converted* is that same group, so the local copy takes the link's place,
  which makes the order of the conversion free.
* A group whose child the library already stores keeps it, but the copy arrives
  with that child dropped to `None`: a `.blend` cannot link a datablock from
  itself, `link=False` and `link=True` alike. Its links go with it, a group node
  without a tree having no sockets, so the source records the names and the copy's
  links by node and socket identifier and the copies are re-pointed and re-wired.
  A **Viewer**'s links are left out, its sockets being the node editor's; a name or
  socket that resolves nowhere stops the run.
* Handing a node its tree rebuilds its sockets from the child's interface, so
  every input value comes back at its default. The values are recorded with the
  names and put back onto the sockets carrying the same identifier, only a socket
  holding a value of its own being carried: numbers, text, menu identifiers and the
  short float vectors, a geometry or virtual socket holding nothing and an ID
  socket pointing into the file being emptied. A value the copy cannot take stops
  the run like a missing socket; the append, `user_remap` and the follower pass
  carry the datablock whole.
* A **multi-input** socket keeps the order it displays. Join Geometry's stacks its
  links by `NodeLink.multi_input_sort_id`, which `links.new()` cannot set: a new
  link takes the current count while survivors keep theirs, so noodles remade after
  a restored child land last. The source records, per such socket, the tail node and
  socket identifier in sort order, and the copies empty the socket and make its
  links again in that order when the two differ. A socket already in order is left
  alone; one that cannot be refilled stops the run before the library is written.
* The files that used those groups *through* the converted file are repointed once
  both stages have succeeded, from a list gathered before the run. Only files
  linking a group **from** the converted file are rewritten; one keeping its own
  copy of the name, or linking it from a third file, is skipped and reported. Each
  follower is opened and saved **once**, whatever the number of groups it takes
  over.
* A file that stores one group named after another — `Dup` beside `Dup.001` — is
  refused before anything is written, with the pairs listed. See §7.6.

### 3.9 Pushing a single group into the library

The transition moves a whole file; `node.myn_push_node_group` is the same move for
the one group selected in a Node editor, in the other direction from §3.2. It
asks before acting, and its dialog names the group, the file it leaves and the
library it enters:

* The library receives the group and the file ends up **linking** it back, so the
  group has one home, as after §3.8 — unless nothing in the file used it, in which
  case the link goes too (§7.5). A group this file does not store — one it
  links from elsewhere — is refused, as is the library file itself; nothing is
  written.
* A name the library already stores is what **Overwrite** is about, and the tick
  is always in the dialog — a tick that appears only once the clash exists is one
  nobody finds. Without it the run stops before anything is written, with the name
  reported. With it, the
  datablock in the way hands its users over first: the groups **stored in the
  library** that used it point at the copy afterwards, so parents in the library
  keep working under the same name. A group the library *links from the file being
  pushed* is that same group — the link is what the append replaces, and it needs
  no overwrite.
* A group node inside the pushed group that used a group **the library stores**
  arrives with its child dropped, for the reason §3.8 gives. It is re-pointed at
  the library's copy, and the values, the noodles and the multi-input order that
  went with its sockets come back by node name and socket identifier under §3.8's
  rules; a name, socket or value that resolves nowhere stops the run. Whatever
  that child uses then resolves inside the library, which is what lets a chain of
  any depth survive the push.
* A child **stored in the file being pushed** is refused before anything is
  written, with the node and child named: the append would copy it into the
  library, giving a group that has a home a second one. Push that child first, or
  convert the file with §3.8. A group node pointing at no group is refused the
  same way.
* The files that linked the group **from the pushed file** are repointed at the
  library, each opened and saved once, using a list gathered before the run. The
  operator saves and reloads the open file, since the disk work happens in another
  process; the cursor turns `WAIT` while it runs and undo does not cover it
  (§7.2).

## 4. Internals

Supporting machinery. No user ever calls these directly; they exist so the
operators in section 3 obey section 2.

| Area | API | Notes |
|---|---|---|
| Home resolution | `resolve_library_path`, `file_contains_node_group` | Absolute path of the library a group is linked from, `None` when it is local; whether a file references a group, an unparseable file counting as yes |
| Discovery | `all_blend_files` | The `.blend` files of the project folder, sorted by name |
| Reading a file | `fast_scan.read_summary` | Streams one `.blend` and returns the `NT` names it stores plus the `LI` paths it links, no temporary copy. `None` means read this one with BAT (unknown magic, truncation, unrecognised DNA, missing decompressor), never "stores nothing" |
| Reference index | `group_references`, `referencing_files`, `_file_index`, `_load_index`, `_save_index` | One pass over the folder giving `group name -> files`, plus an `UNREADABLE` key; each file's contribution cached on its `(mtime, size)` |
| File inspection (BAT) | `bat_utils`: `strip_id_code`, `local_node_group_name`, `library_filepath`, `node_groups_in_blend`, `libraries_in_blend` | Reads `NT`/`LI` blocks; the directory entry carries a two-letter code, stripped before comparing; `library_filepath` reads `(b"id", b"lib")` because `bNodeTree` has no top-level `lib` |
| Settings indirection | `preferences.settings()` -> `Settings` | Dataclass mirroring the registered `AddonPreferences`, and the source of truth when the add-on is not enabled; RNA structs cannot be instantiated outside the registry |
| Background rewriting | `_blender_command`, `_run_blender_script`, `_move_group_script`, `_rename_group_script`, `_remap_script`, `_push_script`, `_run_in_parallel`, `_script_succeeded` | Generated scripts, one per rewrite task, split across worker processes: one per core up to eight, chunks balanced by file size |
| Analysis / GUI split | `find_users` (pure), `open_pinned_windows` (GUI only) | Keeps the socket analysis usable in `--background` |

Background work runs on `bpy.app.binary_path`, the binary the session runs on:
another build would rewrite files with a version it cannot reliably read back.
Every link is created with `relative=True`, so a folder can be moved.

`move_ng_to_lib` resolves the group's home, then runs `_move_group_script`, which
appends the group to the library and has the old home hand its users over to a link
and drop its copy, both stages sharing one process. Targets come from
`group_references()` rather than a per-check re-read, and the followers are
collected *before* anything on disk is touched; `remap_in_followers` and
`remap_name_in_files` are the shared rewrite passes. `push_ng_to_lib` reads the
same index for the followers it will repoint, then runs `_push_script`: one
process, two stages, `store` then `handover`. `store` reads the pushed group out
of the source, appends it into the library, merges back the copies the append
dragged in, replaces the datablock under the same name and saves; `handover`
reopens the source, frees the name, links the group back from the library, moves
its users onto the link and drops the copy. The library is written first, so a
failure in the second stage leaves the group in both files rather than nowhere.

## 5. Code map

```
src/move_yo_node/__init__.py    operators, subprocess scripts, reference index
src/move_yo_node/preferences.py Settings dataclass + AddonPreferences
src/move_yo_node/fast_scan.py   streaming .blend reader behind the index
src/move_yo_node/bat_utils.py   thin wrappers over blender_asset_tracer
src/move_yo_node/node_report.py the per-file report and its operator
src/move_yo_node/migration.py   the transition, followers included
src/move_yo_node/push.py        pushing one group into the library, dialog included
src/move_yo_node/ui.py          sidebar panel listing every operator
src/move_yo_node/wheels/        bundled BAT wheel, declared in the manifest
tests/                          MynTestCase, fixtures, test_*.py
run_tests.py                    launches the suite inside Blender
```

## 6. Testing

```
MYN_BLENDER=<blender 5.3 executable> python run_tests.py              # everything
MYN_BLENDER=<blender 5.3 executable> python run_tests.py test_move    # one module
MYN_BLENDER=<blender 5.3 executable> python run_tests.py -v           # verbose
```

Tests import `bpy`, so they run inside Blender, launched with `--background
--factory-startup --python-exit-code 1`. Blender comes from `MYN_BLENDER`; the
runner exits with status 2 when it is unset and never searches for it. The suite
is the `tests` package at the repo root, fixtures from `tests/build_fixtures.py`,
no `.blend` committed. `MynTestCase` builds a fresh library and its users per test
and points the preferences at it; assertions read the bytes on disk via BAT,
because a move happens in another process. Transition tests set
`build_project = False` and build their own files.

This document asserts nothing about the current pass rate. Run the suite.

## 7. Known problems

1. **Multi-file edits are not atomic.** Files are rewritten one subprocess at a
   time. A failure part-way (disk full, a file locked by another application)
   leaves the project at the state reached so far; there is no rollback.
2. **Blender's undo does not cover it.** The disk work is finished by the time
   an operator returns, so `Ctrl+Z` cannot restore a move or a rename.
3. **The user's other Blender sessions are not consulted.** Nothing locks a
   `.blend`: saving from a session opened before a move overwrites the rewritten
   file with the pre-move links.
4. **The index trusts `(mtime, size)`.** An edit leaving both unchanged — an
   in-place byte patch with the timestamp restored — goes unnoticed and its cached
   links are used; importing a `.blend` normally changes both.
5. **A group that leaves a file it never used leaves nothing behind.** A home
   never uses its own group, so a move out of it removes every trace — if that
   file held nothing else, it stays behind as an empty `.blend`. A push of a group
   nothing used leaves the source with neither the group nor the library link
   (§3.9).
6. **The transition refuses files whose group names collide by suffix.** The
   store stage merges the copies an append drags in by matching the moved group's
   name plus an optional trailing number, the way Blender uniquifies them, so a
   file storing `Dup` and `Dup.001` cannot be converted: `Dup`'s copy arrives as
   `Dup.002`, inside `Dup`'s pattern, and a canonical group can be dropped as a
   stray. The run stops before writing anything; merging by provenance, tagging
   the copies this run created, would remove the refusal.
