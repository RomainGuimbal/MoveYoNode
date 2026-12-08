# MoveYoNode — Node Group Management Tool

## Purpose
Management add-on for moving Blender node groups between files of the same
project. Linked data must stay valid and the dependency hierarchy preserved.

## Blender
Blender 5.3. Every invocation: `--factory-startup`, plus
`bpy.context.preferences.use_preferences_save = False`. Never the GUI, never
no flags, never `--background` alone.

## Comment nodes (Blender 5.3)
Verified by probe, not assumption. The node editor's new Comment node is a real
node, not a frame or an annotation:

- `bpy.types.NodeComment`, created with `tree.nodes.new("NodeComment")`. Its
  `type` and `bl_idname` are both `"NodeComment"`. `nodes.active` accepts it.
- `text` holds the body: multi-line, tabs and leading spaces preserved, no
  practical length cap (13 999 characters round-tripped intact). `width`,
  `height`, `location` and `label` persist through save and load with it.
- Accepted in Geometry, Shader, Compositor and Texture node trees alike.
- The body renders Markdown through md4c: headers, paragraphs, bold / italic /
  monospace, links, inline code and code blocks. Tables are omitted by design;
  bullet lists are not in the documented list and still need checking by eye.
- Never give a comment node a custom color. Default background is the wanted
  look, so no `use_custom_color`, no `color`.
- `SpaceNodeEditor` exposes a writable `tree_type` and no `ui_type`. `space.id`
  is read-only, so a script cannot pin a tree; a node editor shows the active
  object's tree, which means a demo file needs a real object and modifier.

Probe and demo files belong in `.probes/` (gitignored), where the user can open
them, not in a temp dir they never see. A demo is a wired graph — Group Input,
the group node, Group Output, and the comment beside it — never loose nodes
floating in an empty tree.

## Stay inside the repo
Inside the repo, read/search/write/run freely, no permission needed.

**Outside the repo, exactly one thing is allowed: the Blender executable. One
path, one file, nothing around it. No outside reads — not even a listing.**

- Fine: running `blender` from `PATH`, or a path the user gave you.
- Never: checking whether Blender exists, which versions are installed, or
  resolving/confirming a path. Need the path? Ask.
- A file outside becomes readable only if the user pastes its contents.
- `MYN_BLENDER` supplies the path. No machine-specific path in committed code,
  and the runner must not search the filesystem. On this machine `blender` is on
  `PATH`, so `MYN_BLENDER=blender` is the value to use: no need to ask.
- `sys.path`: only `src/` (computed from `__file__`) and the repo root. Nothing
  above the repo root.

## Never touch the user's Blender config
Preferences, startup file, addons, keymaps and themes are personal data.
Never read, list or stat the config folder (`%APPDATA%\Blender Foundation\`,
`~/.config/blender/`, `~/Library/Application Support/Blender/`, anything holding
`userpref.blend` or `startup.blend`) — on any pretext, even to diagnose a bug
the user reports. Never `save_userpref()`, never `save_homefile()`, never install/enable/remove an addon.

## Honesty and loops
- Never say "I could not have caused this" without grepping your own log for
  the commands you actually ran. Otherwise: "I don't know".
- A command that fails or is denied gets at most one retry. Then report and ask.
  Re-running identical calls is a bug, not persistence.
- Never pretend to know.

## Testing
- Do the bare minimum tests.
- Do not hesitate to remove irrelevant tests
- Prefer asking me to test than spending time on testing
- **DO NOT RUN EVERY TEST AT EVERY SIMPLE TASK /!\ **