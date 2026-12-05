# Changelog

## 2.1.0 (2026-12-05)

- Performance improvements: templates are compiled once instead of each
  time they are rendered. With about a hundred hosts and five scripts that
  render about 35 templates per host, the inventory is built about five
  times faster on ansible-core 2.18, and two and a half times faster on
  2.19. If the plugin can't cache templates with the installed
  ansible-core, it displays a warning and compiles them each time, as
  before.

## 2.0.0 (2026-12-05)

- BREAKING CHANGE: `create_group`'s `add_host` must be a boolean. A string
  such as `"no"` used to add the host.
- BREAKING CHANGE: an empty or blank group name written in the script is an
  error when the script is parsed, not only when an instruction that uses it
  runs.
- BREAKING CHANGE: `rename_host` rejects host ranges such as `web[1:3]` and
  names that end with a newline, which it used to take literally.
- BREAKING CHANGE: when a group has the same name as the host, `create_group`
  with `add_host`, `add_host` and the renaming of the host add the host to
  that group, instead of making the group a child.
- BREAKING CHANGE: a `stop` in a block's `always` section stops the script.
  An error that `rescue` did not handle is still raised.
- BREAKING CHANGE: a `run_once` instruction runs for the first host whose
  `when` condition holds, not only for the first host processed. This
  differs from the playbook keyword.
- BREAKING CHANGE: `group_names` follows the groups the script adds the host
  to.
- BREAKING CHANGE: a rename that only changes the case of the host's name is
  applied.
- BREAKING CHANGE: a renamed host keeps its custom address.
- BREAKING CHANGE: with `strictness: host`, the changes the script made for
  a host skipped after an error are undone: the groups it created, the
  memberships and group links it added are removed, the host's facts get
  their previous values back, and the `run_once` instructions it used up
  become available again.
- BREAKING CHANGE: the `block` action's `locals` field, which was ignored, is
  rejected. Use the block's `vars` field instead.
- Renames are checked against the final host names: hosts can swap names or
  take the old name of a renamed host, and renames to or from `localhost`
  work. Hosts renamed to the same name, or to the name of a host that keeps
  it, keep their names; this only skips them, where it used to fail the
  whole inventory source.
- Errors that used to bypass `rescue` and `strictness`, and fail the whole
  inventory source, are now regular errors: malformed instructions (reported
  when the script is parsed), a `when` condition that does not give a
  boolean, a group added to itself, the `all` group made a child, and a
  `rename_host` template that does not give a string.
- `set_var` and `set_fact` accept a null value.
- At `-vvv`, a `rename_host` to the host's own name is traced as keeping the
  name.
- The plugin no longer imports ansible-core helpers that are deprecated.
- Documentation: `strictness` and what happens to a skipped host, the
  variables a script sees, `when` conditions that must give a boolean,
  `run_once` with loops and failures, `fail`'s field (`msg`, not `message`),
  `rename_host`'s `name` field, the scope of the variables set within a
  block, and the `vars` field.

## 1.2.0 (2026-11-30)

- Support for ansible-core 2.19 and later (Ansible 12): templates and
  `when` conditions work again with trusted templates.
- When a host is skipped because of an error, the warning shows the error's
  message; on ansible-core 2.19 and later, it also shows its cause and its
  origin in the script.
- Less output at high verbosity: per-host messages are gone. A summary of
  each script is displayed at `-vv`, and the parsed script at `-vvvv`.
- New `trace_hosts` option (or `RECONSTRUCTED_TRACE_HOSTS` environment
  variable): at `-vvv`, the execution of the script is traced for the
  matching hosts. See the README's "Tracing" section.
- The example no longer enables `jinja2_extensions`, which ansible-core 2.19
  deprecates.

## 1.1.0 (2026-11-21)

- New `debug` action, which displays a message on the standard error.
- Conditions no longer use the templar's environment, which ansible-core
  2.18 deprecates.

## 1.0.0 (2022-11-06)

- First release.
