import abc
import contextlib
import copy
import functools
import keyword
import os
import weakref
from collections import Counter
from fnmatch import fnmatchcase

import jinja2
from ansible import constants as C
from ansible.errors import AnsibleParserError, AnsibleRuntimeError, AnsibleError
from ansible.inventory.helpers import get_group_vars
from ansible.module_utils.parsing.convert_bool import boolean
from ansible.parsing.utils import addresses
from ansible.plugins.inventory import BaseInventoryPlugin
from ansible.utils.vars import combine_vars

try:
    from ansible.template import is_trusted_as_template, trust_as_template
except ImportError:
    # ansible-core < 2.19 renders any template, trusted or not.
    is_trusted_as_template = lambda _: False
    trust_as_template = None

DOCUMENTATION = """
    name: reconstructed
    short_description: A plugin that allows the dynamic construction of groups
    author: Emmanuel BENOÎT
    description:
    - This inventory plugin allows the construction of groups, the optional
      assignment of hosts to these groups and the computation of arbitrary
      facts.
    options:
      plugin:
        description:
        - Token that ensures this is a source file for the C(reconstructed)
          plugin.
        required: True
        choices: ['tseeker.reconstructed.reconstructed','reconstructed']
      instructions:
        description:
        - The list of instructions to be executed in order to generate the
          inventory parts. Each instruction is represented as a dictionnary
          with at least an C(action) field which determines which instruction
          must be executed. The instructions will be executed once for each
          inventory host.
        - The instructions see the host's inventory variables and those of
          the groups the host was in when the script started (not those of
          C(host_vars/) and C(group_vars/) files, which Ansible loads once the
          inventory is built); groups joined during the script do not bring
          their variables. They also see the C(inventory_hostname),
          C(inventory_hostname_short) and C(group_names) magic variables.
          C(group_names) follows the script's changes to the host's groups.
        - Instructions may include various fields that act as control flow.
        - If the C(loop) field is present, it must contain a list (or a Jinja
          template that will return a list). The instruction will be repeated
          for each value in the list. The C(loop_var) field may be added to
          specify the name of the variable into which the current value will
          be written; by default the C(item) variable will be used. Once the
          loop execution ends, the loop variable's previous state is restored.
        - The C(vars) field may contain a table of local variables to set for
          the duration of the instruction, whose values may be Jinja templates.
          They are evaluated in order, once for each loop item, before the
          C(when) condition; once the instruction ends, their previous state
          is restored.
        - The C(when) field, if present, must contain a Jinja expression
          representing a condition which will be checked before the instruction
          is executed. It must evaluate to a boolean, or to a value Ansible
          accepts as a boolean, such as the string C(yes) or the number C(0);
          any other value is an error.
        - The C(run_once) field, a boolean, will ensure that the instruction
          it is attached to will only run for one host at most. Only a host
          for which the C(when) condition holds (for at least one item of a
          loop) uses it up, unlike the playbook keyword where the first
          host's condition decides; that host runs every item whose condition
          holds. An instruction that fails once its condition holds is used
          up too, even if a C(rescue) handles the error.
        - The C(action) field must be set to one of the following values.
        - The C(block) action is another form of flow control, which can be
          used to repeat multiple instructions or make them obey a single
          conditional. The instruction must include a C(block) field, containing
          the list of instructions which are part of the block. In addition, it
          may have a C(rescue) field, containing a list of instructions which
          will be executed on error, and C(always), which may contain a list
          of instructions to execute in all cases. In C(rescue), the
          C(reconstructed_error) local variable contains the error's message.
          The variables that these instructions set, and
          C(reconstructed_error), remain defined after the block; a variable
          that must only exist within the block belongs in its C(vars) field.
        - C(create_group) creates a group. The name of the group must be
          provided using the C(group) field, which must be a valid name or a
          Jinja template that evaluates to a valid name. In addition, a
          C(parent) field containting the name of a single, existing parent
          group (or a Jinja template generating the name) may be provided.
          Finally, the C(add_host) field may be set to a boolean, C(true) if
          the current host must be added to the new group.
        - C(add_child) adds a child group to another group. The name of the
          group being added must be provided in the C(child) entry, while
          the name of the parent must be provided in the C(group) entry. Both
          groups must exist. In addition, the names may be specified using
          Jinja templates.
        - C(add_host) adds the current inventory host to a group. The name
          of the group must be provided in the C(group) entry. The group
          must exist.
        - C(debug) displays a message, which must be provided in the C(msg)
          entry and is evaluated using Jinja, along with the name of the
          current host. The message is written to the standard error.
        - C(fail) causes the computations for the current host to stop with
          an error. The error message may be specified in the C(msg)
          entry; if present, it will be evaluated using Jinja.
        - C(set_fact) and C(set_var) create a fact and a local variable,
          respectively. Local variables will only be kept during the execution
          of the script for the current host, while facts will be added to the
          host's data. The C(name) entry specifies the name of the fact or
          variable while the C(value) entry specifies its value. Both may be
          Jinja templates.
        - C(stop) stops processing the list of instructions for the current
          host.
        - C(rename_host) changes a host's name. The new name must be provided
          in the C(name) entry, which may be a Jinja template. It can only be
          executed once per host. Hosts are renamed once the script has run
          for every host; until then, C(inventory_hostname) keeps the host's
          old name, and a host may take the name of another host that is
          renamed too. A host cannot be renamed to the new name of another
          host, or to the name of a host that keeps it; this is an error for
          the host, which keeps its name and the other effects of the script.
        type: list
        elements: dict
        required: True
      strictness:
        description:
        - What to do when an error that no C(rescue) section handles stops
          the script for a host, at the failing instruction.
        - With C(host), the host is skipped; the error is displayed as a
          warning, and the script goes on with the next host. The skipped
          host stays in the inventory and ends up as if the script had never
          run for it. The groups the script created and the links it added
          between groups are removed, the host leaves the groups the script
          added it to, its facts get their previous values back, it is not
          renamed, and the C(run_once) instructions it used up remain
          available to the next hosts. A host skipped because its new name
          conflicts with another host's keeps the script's other effects.
        - With C(full), the first error aborts the processing of the
          inventory source; Ansible then reports the source as unparsable
          (only a warning unless C(INVENTORY_ANY_UNPARSED_IS_FAILED) is set),
          and the changes the script already made, the failing host's
          included, are not undone.
        required: False
        choices: ['host', 'full']
        default: host
      trace_hosts:
        description:
        - Shell-style patterns matching the names of the hosts whose
          script execution must be traced. Names are matched as they are
          before the script runs, independently of C(rename_host).
        - The trace is displayed with verbosity 3 (C(-vvv)) or higher.
          Independently of this option, the plugin displays a summary for
          each inventory source with verbosity 2 (C(-vv)) or higher, and the
          parsed program with verbosity 4 (C(-vvvv)) or higher.
        required: False
        type: list
        elements: str
        default: []
        env:
          - name: RECONSTRUCTED_TRACE_HOSTS
"""


TEMPLATE_CACHE_ATTR = "_reconstructed_template_cache"
"""The attribute of a Jinja environment that holds its template cache: a weak
reference to the environment the cache was enabled on, and the compiled code
of the templates by source."""


@functools.lru_cache(maxsize=None)
def caching_environment_class(env_class):
    """Return a subclass of a Jinja environment class that caches the code \
            it compiles from template strings.

    ansible-core's templar compiles a template each time it renders it, and
    compiling costs far more than rendering; a script renders the same
    templates for every host. Only the code is cached: each template still
    gets its own object and globals, which ansible-core < 2.19 changes to
    disable lookups. The cache only serves the environment it was enabled on:
    an overlay, or an environment whose attributes were copied from it, may
    have different settings and compiles as usual.

    Args:
        env_class: the class of the environment

    Returns:
        the subclass
    """

    def compile(self, source, *args, **kwargs):
        owner, cache = self.__dict__.get(TEMPLATE_CACHE_ATTR, (None, None))
        # ansible-core 2.19+ escapes backslashes while compiling, if the
        # caller asks for it: a template with a backslash may compile
        # differently from one call to the next.
        if (
            args
            or kwargs
            or owner is None
            or owner() is not self
            or not isinstance(source, str)
            or "\\" in source
        ):
            return super(cls, self).compile(source, *args, **kwargs)
        code = cache.get(source)
        if code is None:
            code = super(cls, self).compile(source)
            cache[source] = code
        return code

    cls = type(
        "TemplateCaching%s" % (env_class.__name__,),
        (env_class,),
        {"compile": compile, "_reconstructed_caching": True},
    )
    return cls


def template_environment(templar):
    """Find a templar's Jinja environment.

    ``Templar.environment`` used to be a plain attribute. The latest 2.18
    releases make it a deprecated property over the internal
    ``Templar._environment``. ansible-core 2.19+ deprecates it too; its
    template engine has the same environment, but the engine is internal.

    Args:
        templar: the templar

    Returns:
        the environment, or ``None`` if it can't be found or isn't a Jinja
        environment
    """
    if trust_as_template is not None:
        env = getattr(getattr(templar, "_engine", None), "environment", None)
    elif isinstance(getattr(type(templar), "environment", None), property):
        env = getattr(templar, "_environment", None)
    else:
        env = getattr(templar, "environment", None)
    return env if isinstance(env, jinja2.Environment) else None


def enable_template_cache(templar, display):
    """Make a templar's Jinja environment cache the code it compiles from \
            template strings.

    If the environment can't be found, a warning is displayed and templates
    are compiled each time they are rendered.

    Args:
        templar: the templar
        display: the display used for the warning
    """
    env = template_environment(templar)
    if env is not None:
        owner, _ = env.__dict__.get(TEMPLATE_CACHE_ATTR, (None, None))
        if owner is not None and owner() is env:
            return
        try:
            # An environment copied from one that caches already has the class.
            if not getattr(env, "_reconstructed_caching", False):
                env.__class__ = caching_environment_class(type(env))
        except TypeError:
            pass
        else:
            setattr(env, TEMPLATE_CACHE_ATTR, (weakref.ref(env), {}))
            return
    display.warning(
        "reconstructed: cannot cache compiled templates with this version of "
        "ansible-core; scripts will run more slowly"
    )


def isidentifier(ident):
    """Check that a value is a valid variable name.

    This is ansible-core's ``ansible.utils.vars.isidentifier``, which is
    deprecated from 2.23 on: an ASCII string that is a Python identifier and
    not a keyword (which includes ``True``, ``False`` and ``None``).

    Args:
        ident: the value to check

    Returns:
        ``True`` if the value is a valid variable name, ``False`` otherwise
    """
    return (
        isinstance(ident, str)
        and ident.isascii()
        and ident.isidentifier()
        and not keyword.iskeyword(ident)
    )


def is_host_name(name):
    """Check that a string is a valid name for a single host.

    ansible-core's ``hostname`` pattern also accepts range syntax such as
    ``web[1:3]``, and only ranges can contain a ``[``. Its final ``$`` also
    matches before a trailing newline, hence ``fullmatch``.

    Args:
        name: the string to check

    Returns:
        ``True`` if the string is a valid host name, ``False`` otherwise
    """
    return bool(addresses.patterns["hostname"].fullmatch(name)) and "[" not in name


def sync_host_groups(host, groups):
    """Set a host's groups to the groups it is a member of and their ancestors.

    Args:
        host: the host
        groups: a list that contains all these groups, whose order is kept
    """
    kept = set()
    for group in groups:
        if host.name in group.host_names:
            kept.add(group)
            kept.update(group.get_ancestors())
    host.groups = [g for g in groups if g in kept]


def remove_host_from_group(group, host):
    """Remove a host from a group.

    ``Group.remove_host`` also removes from the host's groups the ancestors of
    the group that none of the host's other groups descends from, even one the
    host is a member of, so the host's groups are computed again.

    Args:
        group: the group
        host: the host, which must be a member of the group
    """
    groups = list(host.groups)
    group.remove_host(host)
    sync_host_groups(host, groups)


def remove_child_group(parent, child, depths):
    """Remove a group from the children of another group.

    Args:
        parent: the parent group
        child: the child group
        depths: the depth of the child group and of its descendants before it
            was added to the parent
    """
    parent.clear_hosts_cache()
    parent.child_groups.remove(child)
    child.parent_groups.remove(parent)
    for group, depth in depths.items():
        group.depth = depth
    for host in child.get_hosts():
        sync_host_groups(host, host.groups)


INSTR_COMMON_FIELDS = ("action", "loop", "loop_var", "run_once", "vars", "when")
"""Fields that may be present on all instructions."""

INSTR_OWN_FIELDS = {
    "add_child": ("group", "child"),
    "add_host": ("group",),
    "block": ("block", "rescue", "always"),
    "create_group": ("group", "parent", "add_host"),
    "debug": ("msg",),
    "fail": ("msg",),
    "rename_host": ("name",),
    "set_fact": ("name", "value"),
    "set_var": ("name", "value"),
    "stop": (),
}
"""Fields that are specific to each instruction."""

INSTR_FIELDS = {k: set(v + INSTR_COMMON_FIELDS) for k, v in INSTR_OWN_FIELDS.items()}
"""All supported fields for each instruction, including common and specific fields."""


class Tracer:
    """Trace of a script's execution for a single host.

    Lines are displayed with verbosity 3, prefixed with the host's name and
    indented according to the nesting of the instructions.
    """

    def __init__(self, display, host_name):
        """Initialize the tracer.

        Args:
            display: the display instance to write to
            host_name: the name of the host being traced
        """
        self._display = display
        self._host_name = host_name
        self._depth = 0

    def __call__(self, message, *args):
        """Display a line of the trace.

        Args:
            message: the line, or a format string if arguments follow
            args: the format string's arguments
        """
        if args:
            message = message % args
        self._display.vvv("  " * self._depth + message, host=self._host_name)

    @contextlib.contextmanager
    def nested(self):
        """Indent the lines traced within the ``with`` block."""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1


class NoTracer:
    """Tracer for hosts that are not traced, which formats and displays nothing."""

    def __call__(self, message, *args):
        pass

    def nested(self):
        return contextlib.nullcontext()


NO_TRACE = NoTracer()
"""The tracer shared by all hosts that are not traced."""


class Context:
    """Script execution context.

    This class contains the script's context when it is executed for a given
    host. This includes the variable storage instance, the host's new name if a
    ``rename_host`` instruction has been executed, the tracer, and the undo
    journal: the functions that undo each change the script made to the
    inventory's groups or to the ``run_once`` instructions, in the order of the
    changes.
    """

    def __init__(self, host_vars, trace=NO_TRACE):
        """Initialize the context.

        Args:
            host_vars: the host variables
            trace: the tracer for the host
        """
        self.variables = VariableStorage(host_vars)
        self.new_name = None
        self.trace = trace
        self.undo = []


class VariableStorage:
    """Variable storage and cache.

    This class implements storage for local variables, with the ability to save
    some of them and then restore them. It also implements a cache that combines
    both local variables and host facts.
    """

    def __init__(self, host_vars):
        """Initialize the cache using the specified mapping of host variables.

        Args:
            host_vars: the host variables
        """
        self._host_vars = host_vars
        self._script_vars = {}
        self._script_stack = []
        # The templar's variables: ansible-core 2.19+ requires a plain dict.
        self.cache = host_vars.copy()

    def push_locals(self, variables):
        """Push the state of some local variables to the stack.

        This method will add a record containing the state of some variables to
        the stack so it may be restored later. The state for a single variable
        consists in a flag indicating whether the variable existed or not, and
        its value if it did.

        Args:
            variables: an iterable of variable names whose state must be pushed
        """
        data = {}
        for v in variables:
            if v in self._script_vars:
                se = (True, copy.copy(self._script_vars[v]))
            else:
                se = (False, None)
            data[v] = se
        self._script_stack.append(data)

    def pop_locals(self):
        """Restore the state of local variables from the stack.

        This method will restore state entries that were saved by
        :py:meth:`push_locals`. Local variables that didn't exist then
        will be deleted, while variables which actually existed will be
        restored. The cache will be reset.
        """
        restore = self._script_stack.pop()
        unchanged = 0
        for vn, vv in restore.items():
            existed, value = vv
            if existed:
                self._script_vars[vn] = value
            elif vn in self._script_vars:
                del self._script_vars[vn]
            else:
                unchanged += 1
        if unchanged != len(restore):
            self.cache = self._host_vars.copy()
            self.cache.update(self._script_vars)

    def set_host_var(self, name, value):
        """Set a host variable.

        This method sets the value of a host variable in the appropriate
        mapping, and updates the cache as will unless a local variable with the
        same name exists.

        Note: the actual inventory is not modified, only the local copy of
        host variables is.

        Args:
            name: the name of the variable
            value: the value of the variable
        """
        self._host_vars[name] = value
        if name not in self._script_vars:
            self.cache[name] = value

    def __setitem__(self, k, v):
        self._script_vars[k] = v
        self.cache[k] = v


class RcInstruction(abc.ABC):
    """An instruction that can be executed by the plugin."""

    DEFAULT_LOOP_VAR = "item"
    """The name of the default loop variable."""

    def __init__(self, inventory, templar, display, action):
        self._inventory = inventory
        self._templar = templar
        self._display = display
        self._action = action
        self._condition = None
        self._executed_once = None
        self._loop = None
        self._loop_var = None
        self._vars = {}
        self._save = None

    def __repr__(self):
        """Builds a compact debugging representation of the instruction, \
                including any conditional or iteration clause."""
        flow = []
        if self._condition is not None:
            flow.append("when=%s" % (repr(self._condition),))
        if self._loop is not None:
            flow.append(
                "loop=%s, loop_var=%s" % (repr(self._loop), repr(self._loop_var))
            )
        if len(self._vars) != 0:
            flow.append("vars=%s" % (repr(self._vars),))
        if self._executed_once is not None:
            flow.append("run_once")
        if flow:
            output = "{%s}" % (", ".join(flow),)
        else:
            output = ""
        output += self.repr_instruction_only()
        return output

    def repr_instruction_only(self):
        """Builds a compact debugging representation of the instruction itself."""
        return "%s()" % (self._action,)

    def trace_label(self):
        """Builds the line that introduces the instruction in a host's trace.

        The line contains the action and the fields that identify what it
        applies to, as written in the script; the trace shows their values
        after the instruction runs.
        """
        return " ".join(
            [self._action] + [" ".join(f.split()) for f in self.trace_fields()]
        )

    def trace_fields(self):
        """Return the fields that identify what the instruction applies to.

        Returns:
            a list of strings, possibly empty
        """
        return []

    def dump(self):
        """Builds a representation of the instruction over multiple lines.

        This method generates a representation of the instruction, including
        any conditional or iteration clause, over multiple lines. It is meant
        to be used when generating a dump of the parsed program for high
        verbosity values.

        Returns:
            a list of strings (one for each line)
        """
        output = []
        if self._executed_once is not None:
            output.append("{run_once}")
        if self._loop is not None:
            output.append("{loop[%s]: %s}" % (self._loop_var, repr(self._loop)))
        for var in self._vars:
            output.append("{var %s=%s}" % (var, repr(self._vars[var])))
        if self._condition is not None:
            output.append("{when: %s}" % (repr(self._condition),))
        output.extend(self.dump_instruction())
        return output

    def dump_instruction(self):
        """Builds the multi-line debugging representation of the instruction.

        This method returns a list of strings that correspond to the output
        lines that represent the instruction.

        Returns:
            a list of strings (one for each line)
        """
        return [self.repr_instruction_only()]

    def parse(self, record):
        """Parse the instruction's record.

        This method ensures that no unsupported fields are present in the
        instruction's record. It then extracts the conditional clause and the
        iteration clause, if they are present. Finally it calls ``parse_action``
        in order to extract the instruction itself.

        Args:
            record: the dictionnary that contains the instruction
        """
        assert "action" in record and record["action"] == self._action
        # Ensure there are no unsupported fields
        extra_fields = set(record.keys()).difference(INSTR_FIELDS[self._action])
        if extra_fields:
            raise AnsibleParserError(
                "%s: unsupported fields: %s"
                % (self._action, ", ".join(map(str, extra_fields)))
            )
        # Extract the loop, condition and local variable clauses
        self.parse_condition(record)
        self.parse_loop(record)
        self._vars = self.parse_vars(record)
        self.parse_run_once(record)
        # Cache the list of variables to save before execution
        save = list(self._vars.keys())
        if self._loop is not None:
            save.append(self._loop_var)
        self._save = tuple(save)
        # Process action-specific fields
        self.parse_action(record)

    def parse_condition(self, record):
        """Parse the ``when`` clause of an instruction.

        If the ``when`` clause is present, ensure it contains a string then
        store it.

        Args:
            record: the YAML data

        Raises:
            AnsibleParserError: if the ``when`` clause is present but does not \
                    contain a string
        """
        if "when" not in record:
            return
        if not isinstance(record["when"], str):
            raise AnsibleParserError(
                "%s: 'when' clause is not a string" % (self._action,)
            )
        self._condition = record["when"]

    def parse_loop(self, record):
        """Parse the ``loop`` and ``loop_var`` clauses of an instruction.

        Check for proper usage of both the ``loop`` and ``loop_var`` clauses,
        then extract the values and store them.

        Args:
            record: the instruction's YAML data

        Raises:
            AnsibleParserError: when ``loop_var`` is being used without \
                ``loop``, when the type of either is incorrect, or when the \
                value of ``loop_var`` is not a valid identifier.
        """
        if "loop" not in record:
            if "loop_var" in record:
                raise AnsibleParserError(
                    "%s: 'loop_var' clause found without 'loop'" % (self._action,)
                )
            return
        loop = record["loop"]
        if not isinstance(loop, (str, list)):
            raise AnsibleParserError(
                "%s: 'loop' clause is neither a string nor a list" % (self._action,)
            )
        loop_var = record.get("loop_var", RcInstruction.DEFAULT_LOOP_VAR)
        if not isinstance(loop_var, str):
            raise AnsibleParserError(
                "%s: 'loop_var' clause is not a string" % (self._action,)
            )
        if not isidentifier(loop_var):
            raise AnsibleParserError(
                "%s: 'loop_var' value '%s' is not a valid identifier"
                % (self._action, loop_var)
            )
        self._loop = loop
        self._loop_var = loop_var

    def parse_vars(self, record):
        """Parse local variable definitions from the record.

        This method checks for a ``vars`` section in the YAML data, and extracts
        it if it exists.

        Args:
            record: the YAML data for the instruction

        Returns:
            a dictionnary that contains the variable definitions

        Raises:
            AnsibleParserError: when the ``vars`` entry is invalid or contains \
                    invalid definitions
        """
        if "vars" not in record:
            return {}
        if not isinstance(record["vars"], dict):
            raise AnsibleParserError(
                "%s: 'vars' should be a dictionnary" % (self._action,)
            )
        for k, v in record["vars"].items():
            if not isinstance(k, str):
                raise AnsibleParserError(
                    "%s: vars identifiers must be strings" % (self._action,)
                )
            if not isidentifier(k):
                raise AnsibleParserError(
                    "%s: '%s' is not a valid identifier" % (self._action, k)
                )
        return record["vars"]

    def parse_run_once(self, record):
        """Parse an instruction's ``run_once`` clause.

        Args:
            record: the YAML data for the instruction

        Raises:
            AnsibleParserError: when the clause is present but does not \
                contain a boolean
        """
        if "run_once" not in record:
            return
        if not isinstance(record["run_once"], bool):
            raise AnsibleParserError("%s: run_once must be a boolean" % (self._action,))
        if record["run_once"]:
            self._executed_once = False

    def parse_group_name(self, record, name):
        """Parse a field containing the name of a group, or a template.

        This helper method may be used by implementations to extract either a
        group name or a template from a field. If the string cannot possibly be
        a Jinja template, it will be stripped of extra spaces then checked for
        emptiness and invalid characters.

        Args:
            record: the dictionnary that contains the instruction
            name: the name of the field to read

        Returns:
            a tuple consisting of a boolean that indicates whether the string
            may be a template or not, and the string itself.
        """
        if name not in record:
            raise AnsibleParserError("%s: missing '%s' field" % (self._action, name))
        group = record[name]
        if not isinstance(group, str):
            raise AnsibleParserError(
                "%s: '%s' field must be a string" % (self._action, name)
            )
        may_be_template = self._templar.is_possibly_template(group)
        if not may_be_template:
            group = group.strip()
            if not group or C.INVALID_VARIABLE_NAMES.findall(group):
                raise AnsibleParserError(
                    "%s: invalid group name '%s' in field '%s'"
                    % (self._action, group, name)
                )
        return may_be_template, group

    @abc.abstractmethod
    def parse_action(self, record):
        """Parse the instruction-specific fields.

        This method must be overridden to read all necessary data from the input
        record and configure the instruction.

        Args:
            record: the dictionnary that contains the instruction
        """
        raise NotImplementedError

    def run_for(self, host_name, context):
        """Execute the instruction for a given host.

        This method is the entry point for instruction execution. Depending on
        whether an iteration clause is present or not, it will either call
        :py:meth:`run_iteration` directly or evaluate the loop data then run it
        once for each item, after setting the loop variable.

        Args:
            host_name: the name of the host to execute the instruction for
            context: the execution context

        Returns:
            ``True`` if execution must continue, ``False`` if it must be
            interrupted
        """
        trace = context.trace
        trace(self.trace_label())
        with trace.nested():
            if self._executed_once is True:
                trace("run_once: already executed, skipped")
                return True
            # Save previous loop and local variables state
            context.variables.push_locals(self._save)
            try:
                # Instructions without loops
                if self._loop is None:
                    return self.run_iteration(host_name, context)
                # Loop over all values
                values = self.evaluate_loop(host_name, context.variables)
                trace("loop: %r", values)
                for value in values:
                    trace("%s=%r", self._loop_var, value)
                    with trace.nested():
                        context.variables[self._loop_var] = value
                        if not self.run_iteration(host_name, context):
                            return False
                return True
            finally:
                # Restore loop variable state
                context.variables.pop_locals()

    def run_iteration(self, host_name, context):
        """Check the condition if it exists, then run the instruction.

        Args:
            host_name: the name of the host to execute the instruction for
            context: the execution context

        Returns:
            ``True`` if execution must continue, ``False`` if it must be
            interrupted
        """
        trace = context.trace
        self.compute_locals(context.variables)
        for key in self._vars:
            trace("var %s = %r", key, context.variables.cache[key])
        if not self.evaluate_condition(host_name, context.variables):
            trace("when %r: false, skipped", self._condition)
            return True
        if self._condition is not None:
            trace("when %r: true", self._condition)
        if self._executed_once is False:
            # Used up before the action runs, so that an action whose error
            # is rescued is not attempted again for the next host. A host
            # skipped after an error makes it available again.
            self._executed_once = True
            context.undo.append(
                functools.partial(setattr, self, "_executed_once", False)
            )
        return self.execute_action(host_name, context)

    def evaluate_condition(self, host_name, variables):
        """Evaluate the condition for an instruction's execution.

        Args:
            host_name: the name of the host to execute the instruction for
            variables: the variable storage instance

        Returns:
            ``True`` if there is no conditional clause for this instruction, or
            if there is one and Ansible's ``boolean()`` considers its value
            true; ``False`` otherwise.

        Raises:
            AnsibleRuntimeError: when the condition evaluates to a value that \
                ``boolean()`` rejects
        """
        if self._condition is None:
            return True
        t = self._templar
        t.available_variables = variables.cache
        template = "{{%s}}" % (self._condition,)
        if is_trusted_as_template(self._condition):
            # The wrapper is a new string, which the templar would not render
            # unless it inherits the trust of the condition it was built from.
            template = trust_as_template(template)
        value = t.template(template)
        try:
            return boolean(value)
        except TypeError:
            raise AnsibleRuntimeError(
                "%s: condition '%s' did not evaluate to a boolean (%r)"
                % (self._action, self._condition, value)
            ) from None

    def compute_locals(self, variables):
        """Compute local variables.

        This method iterates through all local variable definitions and runs
        them through the templar.

        Args:
            variables: the variable storage instance
        """
        self._templar.available_variables = variables.cache
        for key, value in self._vars.items():
            result = self._templar.template(value)
            variables[key] = result

    def evaluate_loop(self, host_name, variables):
        """Evaluate the values to iterate over when a ``loop`` is defined.

        Args:
            host_name: the name of the host to execute the instruction for
            variables: the variable storage instance

        Returns:
            the list of items to iterate over
        """
        self._templar.available_variables = variables.cache
        value = self._templar.template(self._loop)
        if not isinstance(value, list):
            raise AnsibleRuntimeError(
                "template '%s' did not evaluate to a list" % (self._loop,)
            )
        return value

    def get_templated_group(self, variables, may_be_template, name, must_exist=False):
        """Extract a group name from its source, optionally ensure it exists, \
            then return it.

        Args:
            variables: the variable storage instance
            may_be_template: a flag that indicates whether the name should be \
                processed with the templar.
            name: the name or its template
            must_exist: a flag that, if ``True``, will cause an exception to \
                be raised if the group does not exist.

        Returns:
            the name of the group
        """
        if may_be_template:
            self._templar.available_variables = variables.cache
            real_name = self._templar.template(name)
            if not isinstance(real_name, str):
                raise AnsibleRuntimeError(
                    "%s: '%s' did not coalesce into a string" % (self._action, name)
                )
            real_name = real_name.strip()
            if not real_name or C.INVALID_VARIABLE_NAMES.findall(real_name):
                raise AnsibleRuntimeError(
                    "%s: '%s' is not a valid group name" % (self._action, real_name)
                )
        else:
            real_name = name
        if must_exist and real_name not in self._inventory.groups:
            raise AnsibleRuntimeError(
                "%s: group '%s' does not exist" % (self._action, real_name)
            )
        return real_name

    def update_group_names(self, host_name, context):
        """Update the ``group_names`` host variable after a change to groups.

        The host's variables, including ``group_names``, are computed before
        the first instruction. Instructions that may add the host to a group,
        directly or through a parent, call this so that the instructions that
        follow see the host's current groups. ``Host.get_magic_vars`` computes
        the value as it does for the initial one, and a local variable of the
        same name keeps hiding it.

        Args:
            host_name: the name of the host being processed
            context: the execution context
        """
        group_names = self._inventory.hosts[host_name].get_magic_vars()["group_names"]
        context.variables.set_host_var("group_names", group_names)

    def add_host_to(self, group, host_name, context):
        """Add the host to a group, and record how to undo it.

        Args:
            group: the name of the group, which must exist
            host_name: the name of the host being processed
            context: the execution context
        """
        group_obj = self._inventory.groups[group]
        if host_name in group_obj.host_names:
            return
        self._inventory.add_host(host_name, group=group)
        context.undo.append(
            functools.partial(
                remove_host_from_group, group_obj, self._inventory.hosts[host_name]
            )
        )

    def add_child_to(self, group, child, context):
        """Add a group to the children of another group, and record how to \
                undo it.

        Args:
            group: the name of the parent group, which must exist
            child: the name of the child group, which must exist
            context: the execution context
        """
        parent_obj = self._inventory.groups[group]
        child_obj = self._inventory.groups[child]
        if child_obj in parent_obj.child_groups:
            return
        depths = {g: g.depth for g in child_obj.get_descendants(include_self=True)}
        self._inventory.add_child(group, child)
        context.undo.append(
            functools.partial(remove_child_group, parent_obj, child_obj, depths)
        )

    @abc.abstractmethod
    def execute_action(self, host_name, context):
        """Execute the instruction.

        This method must be overridden to implement the actual action of the
        instruction.

        Args:
            host_name: the name of the host to execute the instruction for
            context: the execution context for the current host

        Return:
            ``True`` if the script's execution should continue, ``False`` if
            it should be interrupted.
        """
        raise NotImplementedError


class RciCreateGroup(RcInstruction):
    """``create_group`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "create_group")
        self._group_mbt = None
        self._group_name = None
        self._parent_mbt = None
        self._parent_name = None
        self._add_host = None

    def repr_instruction_only(self):
        output = "%s(group=%s" % (self._action, repr(self._group_name))
        if self._parent_name is not None:
            output += ",parent=" + repr(self._parent_name)
        output += ",add_host=" + repr(self._add_host) + ")"
        return output

    def trace_fields(self):
        return [self._group_name]

    def parse_action(self, record):
        assert self._group_mbt is None and self._group_name is None
        assert self._parent_mbt is None and self._parent_name is None
        assert self._add_host is None
        self._add_host = record.get("add_host", False)
        if not isinstance(self._add_host, bool):
            raise AnsibleParserError("%s: add_host must be a boolean" % (self._action,))
        self._group_mbt, self._group_name = self.parse_group_name(record, "group")
        if "parent" in record:
            self._parent_mbt, self._parent_name = self.parse_group_name(
                record, "parent"
            )

    def execute_action(self, host_name, context):
        assert not (
            self._group_mbt is None
            or self._group_name is None
            or self._add_host is None
        )
        if self._parent_name is not None:
            parent = self.get_templated_group(
                context.variables, self._parent_mbt, self._parent_name, must_exist=True
            )
        name = self.get_templated_group(
            context.variables, self._group_mbt, self._group_name
        )
        if self._parent_name is not None and parent == name:
            raise AnsibleRuntimeError(
                "%s: group '%s' cannot be its own parent" % (self._action, name)
            )
        if self._parent_name is not None and name == "all":
            raise AnsibleRuntimeError(
                "%s: group 'all' cannot have a parent" % (self._action,)
            )
        if name in self._inventory.groups:
            effects = ["exists"]
        else:
            self._inventory.add_group(name)
            # The journal undoes the links and memberships of the group first.
            context.undo.append(
                functools.partial(self._inventory.groups.pop, name, None)
            )
            effects = ["created"]
        if self._parent_name is not None:
            self.add_child_to(parent, name, context)
            effects.append("child of " + parent)
        if self._add_host:
            self.add_host_to(name, host_name, context)
            effects.append("host added")
        self.update_group_names(host_name, context)
        context.trace("group %s: %s", name, ", ".join(effects))
        return True


class RciAddHost(RcInstruction):
    """``add_host`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "add_host")
        self._may_be_template = None
        self._group = None

    def repr_instruction_only(self):
        return "%s(group=%s)" % (self._action, repr(self._group))

    def trace_fields(self):
        return [self._group]

    def parse_action(self, record):
        assert self._may_be_template is None and self._group is None
        self._may_be_template, self._group = self.parse_group_name(record, "group")

    def execute_action(self, host_name, context):
        assert not (self._may_be_template is None or self._group is None)
        name = self.get_templated_group(
            context.variables, self._may_be_template, self._group, must_exist=True
        )
        self.add_host_to(name, host_name, context)
        self.update_group_names(host_name, context)
        context.trace("host added to group %s", name)
        return True


class RciAddChild(RcInstruction):
    """``add_child`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "add_child")
        self._group_mbt = None
        self._group_name = None
        self._child_mbt = None
        self._child_name = None

    def repr_instruction_only(self):
        return "%s(group=%s, child=%s)" % (
            self._action,
            repr(self._group_name),
            repr(self._child_name),
        )

    def trace_fields(self):
        return [self._child_name, "to", self._group_name]

    def parse_action(self, record):
        assert self._group_mbt is None and self._group_name is None
        assert self._child_mbt is None and self._child_name is None
        self._group_mbt, self._group_name = self.parse_group_name(record, "group")
        self._child_mbt, self._child_name = self.parse_group_name(record, "child")

    def execute_action(self, host_name, context):
        assert not (self._group_mbt is None or self._group_name is None)
        assert not (self._child_mbt is None or self._child_name is None)
        group = self.get_templated_group(
            context.variables, self._group_mbt, self._group_name, must_exist=True
        )
        child = self.get_templated_group(
            context.variables, self._child_mbt, self._child_name, must_exist=True
        )
        if child == group:
            raise AnsibleRuntimeError(
                "%s: group '%s' cannot be its own child" % (self._action, group)
            )
        if child == "all":
            raise AnsibleRuntimeError(
                "%s: group 'all' cannot have a parent" % (self._action,)
            )
        self.add_child_to(group, child, context)
        self.update_group_names(host_name, context)
        context.trace("group %s added to group %s", child, group)
        return True


class RciSetVarOrFact(RcInstruction):
    """Implementation of the ``set_fact`` and ``set_var`` instructions."""

    def __init__(self, inventory, templar, display, is_fact):
        action = "set_" + ("fact" if is_fact else "var")
        super().__init__(inventory, templar, display, action)
        self._is_fact = is_fact
        self._var_name = None
        self._name_may_be_template = None
        self._var_value = None

    def repr_instruction_only(self):
        return "%s(name=%s, value=%s)" % (
            self._action,
            repr(self._var_name),
            repr(self._var_value),
        )

    def trace_fields(self):
        return [self._var_name]

    def parse_action(self, record):
        assert (
            self._var_name is None
            and self._name_may_be_template is None
            and self._var_value is None
        )
        if "name" not in record:
            raise AnsibleParserError("%s: missing 'name' field" % (self._action,))
        name = record["name"]
        if not isinstance(name, str):
            raise AnsibleParserError("%s: 'name' must be a string" % (self._action,))
        if "value" not in record:
            raise AnsibleParserError("%s: missing 'value' field" % (self._action,))
        nmbt = self._templar.is_possibly_template(name)
        if not (nmbt or isidentifier(name)):
            raise AnsibleParserError(
                "%s: '%s' is not a valid variable name" % (self._action, name)
            )
        self._name_may_be_template = nmbt
        self._var_name = name
        self._var_value = record["value"]

    def execute_action(self, host_name, context):
        # The value may legitimately be None; the name fields tell whether
        # the instruction has been parsed.
        assert not (self._var_name is None or self._name_may_be_template is None)
        self._templar.available_variables = context.variables.cache
        if self._name_may_be_template:
            name = self._templar.template(self._var_name)
            if not isinstance(name, str):
                raise AnsibleRuntimeError(
                    "%s: '%s' did not coalesce into a string"
                    % (self._action, self._var_name)
                )
            if not isidentifier(name):
                raise AnsibleRuntimeError(
                    "%s: '%s' is not a valid variable name" % (self._action, name)
                )
        else:
            name = self._var_name
        value = self._templar.template(self._var_value)
        if self._is_fact:
            self._inventory.set_variable(host_name, name, value)
            context.variables.set_host_var(name, value)
        else:
            context.variables[name] = value
        context.trace("%s %s = %r", "fact" if self._is_fact else "var", name, value)
        return True


class RciStop(RcInstruction):
    """``stop`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "stop")

    def parse_action(self, record):
        pass

    def execute_action(self, host_name, context):
        context.trace("script stopped")
        return False


class RciDebug(RcInstruction):
    """``debug`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "debug")
        self._message = None

    def repr_instruction_only(self):
        return "%s(msg=%s)" % (self._action, repr(self._message))

    def parse_action(self, record):
        assert self._message is None
        if "msg" not in record:
            raise AnsibleParserError("%s: missing 'msg' field" % (self._action,))
        self._message = record["msg"]

    def execute_action(self, host_name, context):
        self._templar.available_variables = context.variables.cache
        message = self._templar.template(self._message)
        # The standard output may carry the inventory itself.
        self._display.display("%s: %s" % (host_name, message), stderr=True)
        return True


class RciFail(RcInstruction):
    """``fail`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "fail")
        self._message = None

    def repr_instruction_only(self):
        if self._message is None:
            return "%s()" % (self._action,)
        else:
            return "%s(%s)" % (self._action, self._message)

    def parse_action(self, record):
        self._message = record.get("msg", None)

    def execute_action(self, host_name, context):
        if self._message is None:
            message = "fail requested (%s)" % (host_name,)
        else:
            self._templar.available_variables = context.variables.cache
            message = self._templar.template(self._message)
        context.trace("failed: %s", message)
        raise AnsibleRuntimeError(message)


class RciRenameHost(RcInstruction):
    """``rename_host`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "rename_host")
        self._name = None
        self._name_may_be_template = None

    def repr_instruction_only(self):
        return "%s(name=%s)" % (self._action, repr(self._name))

    def trace_fields(self):
        return [self._name]

    def parse_action(self, record):
        assert self._name is None and self._name_may_be_template is None
        if "name" not in record:
            raise AnsibleParserError("%s: missing 'name' field" % (self._action,))
        name = record["name"]
        if not isinstance(name, str):
            raise AnsibleParserError("%s: 'name' must be a string" % (self._action,))
        nmbt = self._templar.is_possibly_template(name)
        if not (nmbt or is_host_name(name)):
            raise AnsibleParserError(
                "%s: '%s' is not a valid host name" % (self._action, name)
            )
        self._name_may_be_template = nmbt
        self._name = name

    def execute_action(self, host_name, context):
        if context.new_name is not None:
            raise AnsibleRuntimeError("Host has already been renamed")
        if self._name_may_be_template:
            self._templar.available_variables = context.variables.cache
            name = self._templar.template(self._name)
            if not isinstance(name, str):
                raise AnsibleRuntimeError(
                    "%s: '%s' did not coalesce into a string"
                    % (self._action, self._name)
                )
            if not is_host_name(name):
                raise AnsibleRuntimeError(
                    "%s: '%s' is not a valid host name" % (self._action, name)
                )
        else:
            name = self._name
        if name == host_name:
            context.trace("host keeps its name")
        else:
            context.trace("host renamed to %s once all hosts are processed", name)
        context.new_name = name
        return True


class RciBlock(RcInstruction):
    """``block`` instruction implementation."""

    def __init__(self, inventory, templar, display):
        super().__init__(inventory, templar, display, "block")
        self._block = None
        self._rescue = None
        self._always = None

    def repr_instruction_only(self):
        return "%s(block=%s, rescue=%s, always=%s)" % (
            self._action,
            repr(self._block),
            repr(self._rescue),
            repr(self._always),
        )

    def dump_instruction(self):
        output = ["%s(...):" % (self._action,)]
        self.dump_section(output, "block", self._block)
        self.dump_section(output, "rescue", self._rescue)
        self.dump_section(output, "always", self._always)
        return output

    def dump_section(self, output, section_name, section_contents):
        """Dump one of the sections.

        This method is used to create the dump that corresponds to one of the
        ``block``, ``rescue`` or ``always`` lists of instructions.

        Args:
            output: a list of strings to append to
            block_name: the name of the section being dumped
            block_contents: the list of instructions in this section
        """
        if not section_contents:
            return
        output.append("  " + section_name + ":")
        for pos, instr in enumerate(section_contents):
            if pos != 0:
                output.append("")
            output.extend("    " + s for s in instr.dump())

    def parse_action(self, record):
        assert self._block is None and self._rescue is None and self._always is None
        if "block" not in record:
            raise AnsibleParserError("%s: missing 'block' field" % (self._action,))
        self._block = self.parse_block(record, "block")
        if "rescue" in record:
            self._rescue = self.parse_block(record, "rescue")
        else:
            self._rescue = []
        if "always" in record:
            self._always = self.parse_block(record, "always")
        else:
            self._always = []

    def parse_block(self, record, key):
        """Parse the contents of one of the instruction lists.

        This method will extract the instructions for one of the ``block``,
        ``rescue`` and ``always`` sections. The corresponding key must exist
        in the YAML data when the method is called. It will ensure that it is
        a list before reading the instructions it contains.

        Args:
            record: the record of the ``block`` instruction
            key: the section to read (``block``, ``rescue`` or ``always``)

        Returns:
            the list of instructions in the section.
        """
        if not isinstance(record[key], list):
            raise AnsibleParserError(
                "%s: '%s' field must contain a list of instructions"
                % (self._action, key)
            )
        instructions = []
        for record in record[key]:
            instructions.append(
                parse_instruction(self._inventory, self._templar, self._display, record)
            )
        return instructions

    def execute_action(self, host_name, context):
        assert not (self._block is None or self._rescue is None or self._always is None)
        trace = context.trace
        try:
            try:
                trace("block:")
                with trace.nested():
                    result = self.run_section(self._block, host_name, context)
            except AnsibleError as e:
                if not self._rescue:
                    raise
                trace("rescue, after error: %s", e)
                context.variables["reconstructed_error"] = str(e)
                with trace.nested():
                    result = self.run_section(self._rescue, host_name, context)
        finally:
            if self._always:
                trace("always:")
            with trace.nested():
                # No return here: it would swallow an error that rescue did
                # not handle, and a stop must not.
                always_result = self.run_section(self._always, host_name, context)
        return result and always_result

    def run_section(self, section, host_name, context):
        """Execute a single section.

        This method executes the sequence of instructions in a single section.

        Args:
            section: the list of instructions
            host_name: the name of the host being processed
            context: the execution context for the current host

        Returns:
            ``True`` if the script's execution should continue, ``False`` if it
            should be interrupted
        """
        for instruction in section:
            if not instruction.run_for(host_name, context):
                return False
        return True


INSTRUCTIONS = {
    "add_child": RciAddChild,
    "add_host": RciAddHost,
    "block": RciBlock,
    "create_group": RciCreateGroup,
    "debug": RciDebug,
    "fail": RciFail,
    "rename_host": RciRenameHost,
    "set_fact": lambda i, t, d: RciSetVarOrFact(i, t, d, True),
    "set_var": lambda i, t, d: RciSetVarOrFact(i, t, d, False),
    "stop": RciStop,
}


def parse_instruction(inventory, templar, display, record):
    """Check that a record is an instruction with a known action, then parse it.

    Args:
        inventory: the inventory the instruction acts upon
        templar: the templar used to evaluate the instruction's templates
        display: the object used to display messages
        record: the record of the instruction

    Returns:
        the parsed instruction

    Raises:
        AnsibleParserError: when the record isn't a dictionary with a known \
                ``action``, or when the instruction itself is invalid
    """
    if not isinstance(record, dict):
        raise AnsibleParserError("Instruction must be a dictionary: %r" % (record,))
    if "action" not in record:
        raise AnsibleParserError("Instruction has no 'action' field: %r" % (record,))
    action = record["action"]
    if not isinstance(action, str):
        raise AnsibleParserError("'action' field must be a string: %r" % (action,))
    if action not in INSTRUCTIONS:
        raise AnsibleParserError("Unknown action '%s'" % (action,))
    instruction = INSTRUCTIONS[action](inventory, templar, display)
    instruction.parse(record)
    return instruction


class InventoryModule(BaseInventoryPlugin):
    """Constructs groups based on lists of instructions."""

    NAME = "tseeker.reconstructed.reconstructed"

    _template_cache_templar = None
    """The templar the template cache was last enabled for. ansible-core 2.19+
    keeps the plugin's templar from one source to the next."""

    def verify_file(self, path):
        return super().verify_file(path) and path.endswith((".yaml", ".yml"))

    def parse(self, inventory, loader, path, cache=True):
        super().parse(inventory, loader, path, cache)
        self._read_config_data(path)
        source = os.path.basename(path)
        # Read the program
        instr_src = self.get_option("instructions")
        if instr_src is None:
            # ansible-core 2.13 lets a null value through for a required option
            raise AnsibleParserError("The 'instructions' option has no value")
        instructions = []
        for record in instr_src:
            instructions.append(
                parse_instruction(self.inventory, self.templar, self.display, record)
            )
        if self.templar is not self._template_cache_templar:
            enable_template_cache(self.templar, self.display)
            self._template_cache_templar = self.templar
        if self.display.verbosity >= 4:
            self.dump_program(source, instructions)
        if self.display.verbosity >= 3:
            trace_patterns = self.get_option("trace_hosts")
        else:
            trace_patterns = []
        # Execute it for each host
        groups_before = len(self.inventory.groups)
        hosts = list(inventory.hosts)
        renames = {}
        skipped = 0
        for host in hosts:
            trace = self.get_tracer(host, trace_patterns)
            trace("script %s", source)
            try:
                with trace.nested():
                    new_name = self.exec_for_host(host, instructions, trace)
            except AnsibleError as e:
                if self.get_option("strictness") == "full":
                    raise
                self.warn_host_error(host, e)
                skipped += 1
                continue
            if new_name is not None and new_name != host:
                renames[host] = new_name
        # Rename hosts
        conflicts = self.check_renames(renames)
        if conflicts and self.get_option("strictness") == "full":
            raise next(iter(conflicts.values()))
        for host, error in conflicts.items():
            self.warn_host_error(host, error)
        skipped += len(conflicts)
        self.rename_hosts(renames)
        self.display.vv(
            "reconstructed: %s: %d hosts, %d groups created, %d renamed, %d skipped"
            % (
                source,
                len(hosts),
                len(self.inventory.groups) - groups_before,
                len(renames),
                skipped,
            )
        )

    def get_tracer(self, host, patterns):
        """Return the tracer for a host.

        Args:
            host: the name of the host, before the script runs
            patterns: the shell-style patterns of the hosts to trace

        Returns:
            a tracer that displays the host's trace if its name matches one of
            the patterns, or one that displays nothing otherwise
        """
        if any(fnmatchcase(host, pattern) for pattern in patterns):
            return Tracer(self.display, host)
        return NO_TRACE

    def warn_host_error(self, host, error):
        """Display the error that caused a host to be skipped as a warning.

        Args:
            host: the name of the host that was skipped
            error: the exception that interrupted the script
        """
        message = "reconstructed - error on host %s" % (host,)
        if hasattr(self.display, "error_as_warning"):
            # ansible-core 2.19+ keeps the details of some errors in their
            # causes, which only this method displays.
            self.display.error_as_warning(message, error)
        else:
            self.display.warning("%s: %s" % (message, error))

    def exec_for_host(self, host, instructions, trace=NO_TRACE):
        """Execute the program for a single host.

        This method initialises a variable storage instance from the host's
        variables then runs the instructions. With ``strictness: host``, an
        error that interrupts the script is raised once the script's changes
        are undone, so the host ends up as if the script had never run for it.

        Args:
            host: the name of the host to execute for
            instructions: the list of instructions to execute
            trace: the tracer for the host
        """
        host_obj = self.inventory.get_host(host)
        host_vars = host_obj.get_vars()
        host_groups = host_obj.get_groups().copy()
        if not any(g.name == "all" for g in host_groups):
            host_groups.append(self.inventory.groups["all"])
        group_vars = get_group_vars(host_groups)
        context = Context(combine_vars(group_vars, host_vars), trace)
        # Facts only change the host's own variables, through assignments or
        # through combine_vars, which returns a new dictionary.
        saved_vars = dict(host_obj.vars)
        try:
            for instruction in instructions:
                if not instruction.run_for(host, context):
                    break
        except AnsibleError:
            if self.get_option("strictness") == "host":
                for undo in reversed(context.undo):
                    undo()
                host_obj.vars = saved_vars
            raise
        return context.new_name

    def dump_program(self, source, instructions):
        """Dump the whole program with verbosity 4.

        Args:
            source: the name of the inventory source
            instructions: the list of instructions in the program
        """
        output = []
        for pos, instr in enumerate(instructions):
            if pos:
                output.append("")
            output.extend(instr.dump())
        # The trailing empty line separates the program from what follows.
        self.display.vvvv(
            "reconstructed: %s: parsed program:\n\n%s\n\n"
            % (source, "\n".join("  " + s for s in output))
        )

    def check_renames(self, renames):
        """Find the renames that conflict with the final names of the hosts.

        A rename conflicts when its new name is also the new name of another
        host, or the name of a host that keeps it. A host whose rename
        conflicts keeps its name, which may cause another conflict, so the
        check is repeated until there is none left.

        Args:
            renames: the new name of each host to rename, by old name. The
                renames that conflict are removed from it.

        Returns:
            the error for each host whose rename conflicts, by old name, in
            the order they were found
        """
        conflicts = {}
        while True:
            targets = Counter(renames.values())
            found = {}
            for old_name, new_name in renames.items():
                if targets[new_name] > 1:
                    reason = "other hosts are renamed to that name"
                elif new_name in self.inventory.hosts and new_name not in renames:
                    reason = "a host keeps that name"
                else:
                    continue
                found[old_name] = AnsibleRuntimeError(
                    "rename_host: cannot rename %s to %s: %s"
                    % (old_name, new_name, reason)
                )
            if not found:
                return conflicts
            for old_name in found:
                del renames[old_name]
            conflicts.update(found)

    def rename_hosts(self, renames):
        """Rename hosts.

        This method "renames" hosts by removing their inventory records and
        creating new ones with the same data, except for the name. All hosts
        are removed before the new ones are added, so a host may take the old
        name of another.

        Args:
            renames: the new name of each host to rename, by old name. The
                new names must be distinct, and none may be the name of a host
                that is not renamed.
        """
        removed = []
        for old_name, new_name in renames.items():
            host = self.inventory.hosts[old_name]
            group_names = []
            for g in host.get_groups():
                if g.name == "all":
                    continue
                if old_name in g.host_names:
                    group_names.append(g.name)
            self.inventory.remove_host(host)
            # ansible-core's remove_host leaves a removed localhost as the
            # inventory's localhost.
            if self.inventory.localhost is host:
                self.inventory.localhost = None
            removed.append((host, new_name, group_names))
        for host, new_name, group_names in removed:
            self.inventory.add_host(new_name)
            new_host = self.inventory.hosts[new_name]
            new_host._uuid = host._uuid
            if host.address != host.name:
                new_host.address = host.address
            new_host.vars = host.vars
            for group in group_names:
                self.inventory.add_host(new_name, group=group)
