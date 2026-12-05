reconstructed
=============

`reconstructed` is an Ansible inventory plugin which can be used to generate
group hierarchies and place hosts within them based solely on host facts.
This allows functionality similar to what the [ansible.builtin.add_host](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/add_host_module.html)
module can provide, but it is available during inventory construction rather
than playbook execution.

Installation from Ansible Galaxy
--------------------------------

You can install the latest version from Ansible Galaxy repository.

```bash
ansible-galaxy collection install -U tseeker.reconstructed
```

If you are using a *requirements.yml* file to download collections and roles,
you can use these lines:

```yaml
collections:
  - tseeker.reconstructed
```

Usage
-----

A `reconstructed` script can be added to the inventory by creating a YAML
file in the inventory, with the following structure:

```yaml
---
plugin: tseeker.reconstructed.reconstructed
instructions:
  - action: ...
  - action: ...
    # ...
```

Script actions are somewhat similar to playbook tasks. Once a script has been
added, it will be executed once for each host in the input inventory.

Each action record in a script must include an `action` field, which describes
the action to perform. In addition, it may include fields which contain the
action's details, as well as fields which implement various controls that
apply to an action (loops, local variables, etc).

The script can manipulate and use host facts. It sees the host's inventory
variables and those of the groups the host was in when the script started
(not those of `host_vars/` and `group_vars/` files, which Ansible loads once
the inventory is built); groups joined during the script do not bring their
variables. It also sees the `inventory_hostname`, `inventory_hostname_short`
and `group_names` magic variables; `group_names` follows the script's changes
to the host's groups. In addition, local variables which do not pollute the
inventory are used automatically for e.g. loops, and can be defined manually.

### Actions

The following actions may be used in a `reconstructed` script.

#### add_child

This action adds an existing group to the set of another existing group's
children.

It supports the following fields.

  * `group` must contain the name of the parent group, or a Jinja template
    that evaluates to that name. The group must exist.
  * `child` must contain the name of the child group, or a Jinja template
    that evaluates to that name. The group must exist.

#### add_host

The `add_host` action can be used to add the inventory host currently being
processed to a group.

The following field is supported.

  * `group` must contain the name of the group to add the host to. It may
    be a Jinja template. The group in question must exist.

#### block

The `block` action can be used to group multiple actions and to support error
recovery, behaving in many ways like the playbooks' `block`. The following
fields may be used.

  * `block` contains the block's main list of instructions.
  * `rescue` contains a list of instructions that will be executed if an
    error occurs while executing the main list. The `reconstructed_error`
    local variable will contain the message of the error that caused the
    `rescue` list to be executed. This field may be omitted.
  * `always` contains a list of instructions that will be executed after
    both other lists, independently of any error. A `stop` in this list
    interrupts the script, but an error that `rescue` did not handle is still
    raised. This field may be omitted.

The variables that the instructions of these lists set, and
`reconstructed_error`, remain defined after the block. A variable that must
only exist within the block belongs in the block's `vars` field.

#### create_group

The `create_group` action creates an inventory group. In addition, it may
specify the new group's parent and add the current host to the group.

If the group already exists, no error will be raised. The group will be added
to the specified parent and the host will be added to the group if requested.

The following fields are supported.

  * `group` contains the name of the group. It must be present and may contain
    a Jinja template.
  * `parent` may contain the name of an additional group to which the new
    group will be added as a child. The group in question must exist. This
    field is optional and may contain a Jinja template.
  * If the `add_host` field is present, it must contain a boolean which will
    determine whether the current inventory host must be added to the group.

#### debug

This action displays a message, preceded by the name of the current host, on
the standard error. It requires the following field:

  * `msg` contains the message, or a Jinja template that generates it.

#### fail

This action causes the script to fail immediately. The following field may be
used:

  * `msg` may contain a message (or a Jinja template resulting in a message)
    to write to the output. By default the message will be `fail requested`
    followed by the name of the current host.

#### rename_host

This action changes the name of the current host. It can only be executed once
for each host. The actual renaming will occur after the script has completed
its execution for every host: until then, `inventory_hostname` keeps the host's
old name, a host may take the name of another host that is renamed too, and two
hosts may swap their names. A host cannot be renamed to the new name of another
host, or to the name of a host that keeps it, which includes a host whose own
rename is an error; this is an error for the host, which keeps its name and the
other effects of the script. It requires the following field:

  * `name`: the new name of the host, or a Jinja template that evaluates to
    it.

#### set_fact

This action sets an Ansible fact associated to the current host. The following
fields must be set:

  * `name` is the name of the fact to set, or a Jinja template returning the
    name. It must represent a valid fact name.
  * `value` is the fact's new value, or a template computing it.

#### set_var

This action sets a local variable. Local variables are only kept for the
duration of the script's execution for a given host. A local variable will
hide a fact by the same name.

The following fields are required:

  * `name` is the name of the fact to set, or a Jinja template returning the
    name. It must result in a valid fact name.
  * `value` is the variable's new value, or a template computing it.

#### stop

The `stop` action interrupts the execution of the script for the current host.
It requires no additional information.

### Control fields

The following additional fields may be added to any action record to alter its
behaviour.

#### run_once

This field must contain a boolean. If it is `true`, the action will only be
executed for one host. Only a host for which the `when` condition holds (for at
least one item of a loop) uses it up; unlike the playbook keyword, where the
first host's condition decides, a host whose condition is false leaves it for
the next one. The host that uses it up runs every item of the loop whose
condition holds. An action that fails once its condition holds is used up
too, even if a `rescue` handles the error.

#### loop and loop_var

The `loop` field may contain a list or a Jinja template that evaluates to a
list. The action record will be repeated for each item in the list, with a
local variable set to the value of the item.

By default the variable that contains the item is called `item`. However it
is possible to add a `loop_var` field containing a valid variable name to
change it. This variable will be restored to its previous state once the loop
is finished.

#### vars

The `vars` field may contain a table of local variables to set for the duration
of the action. The table's keys are variable names, and its values will be
evaluated using Jinja. During a loop, variables will be evaluated evaluated
once for each loop iteration. Once the action is finished, the local variables
defined using `vars` will disappear.

#### when

The `when` field may be used to check a condition and prevent the execution
of the action it is bound to if the condition isn't satisfied. The condition
is evaluated once for each iteration of a loop. All local variables defined
using `vars` are available for use in the condition.

The condition must evaluate to a boolean, or to a value Ansible accepts as a
boolean, such as the string `yes` or the number `0`; any other value is an
error.

### Errors and strictness

An error stops the script for the current host at the failing instruction,
unless a `block`'s `rescue` section handles it. What happens next depends on
the `strictness` option, which may be set in the script's file:

  * `host` (the default) skips the host: the error is displayed as a warning,
    and the script goes on with the next host. The skipped host stays in the
    inventory and ends up as if the script had never run for it: the groups
    the script created and the links it added between groups are removed, the
    host leaves the groups the script added it to, its facts get their
    previous values back, it is not renamed, and the `run_once` actions it
    used up remain available to the next hosts. A host skipped because its
    new name conflicts with another host's (see `rename_host`) keeps the
    script's other effects.
  * `full` aborts the processing of the inventory source on the first error;
    Ansible then reports the source as unparsable (only a warning unless
    `INVENTORY_ANY_UNPARSED_IS_FAILED` is set), and the changes the script
    already made, the failing host's included, are not undone.

### Tracing

With verbosity 2 (`-vv`) or higher, the plugin displays a summary for each
script: the number of hosts it ran for, of groups it created, of hosts it
renamed and of hosts it skipped because of an error. With verbosity 4
(`-vvvv`) or higher, it also displays the parsed script.

The execution of a script can be traced for some hosts, selected by the
`trace_hosts` option: a list of shell-style patterns matching the names the
hosts have before the script runs. The option may be set in the script's file
or through the `RECONSTRUCTED_TRACE_HOSTS` environment variable, as a
comma-separated list:

```bash
RECONSTRUCTED_TRACE_HOSTS='vm-ldap-*,localhost' ansible-inventory -vvv --graph
```

With verbosity 3 (`-vvv`) or higher, the trace of each selected host is then
displayed. It lists the instructions, the value of local variables, the
result of conditions, loop items, `block` sections and the effects of each
action:

```
<vm-ldap-1> script 01-groups.yml
<vm-ldap-1>   set_fact inv__managed
<vm-ldap-1>     fact inv__managed = True
<vm-ldap-1>   stop
<vm-ldap-1>     when 'not inv__managed': false, skipped
<vm-ldap-1>   create_group svc_{{ inv__service }}
<vm-ldap-1>     group svc_ldap: created, child of by_service, host added
```

Like Ansible's other verbose messages, the summary, the parsed script and the
trace are written to the standard output unless `verbose_to_stderr` is
enabled, which `ansible-inventory --list` requires to keep its output valid.

## To do

  * `create_group.add_host` should allow Jinja templates
