# Changelog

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
