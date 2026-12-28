"""Support annotations for C API elements.

* Reference count annotations for C API functions.
* Stable ABI annotations
* Limited API annotations
* Thread safety annotations for C API functions.

Configuration:
* Set ``refcount_file`` to the path to the reference count data file.
* Set ``stable_abi_file`` to the path to stable ABI list.
* Set ``threadsafety_file`` to the path to the thread safety data file.
"""

from __future__ import annotations

import csv
import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING

from docutils import nodes
from docutils.statemachine import StringList
from sphinx import addnodes
from sphinx.locale import _ as sphinx_gettext
from sphinx.util.docutils import SphinxDirective

if TYPE_CHECKING:
    from collections.abc import Set

    from sphinx.application import Sphinx
    from sphinx.environment import BuildEnvironment
    from sphinx.util.typing import ExtensionMetadata

ABI_KIND_TO_OBJECT_TYPES = {
    "function": ["function"],
    "member": ["member"],
    "struct": ["type"],
    "data": ["var"],
    "const": ["macro"],
    "typedef": ["type"],
    # Some macros are documented as functions
    "macro": ["macro", "function"],
}

ABI_KIND_TO_ROLE = {
    'function': 'func',
    "member": 'member',
    'data': 'data',
    'struct': 'type',
    'macro': 'macro',
    'const': 'macro',
    'typedef': 'type',
}


@dataclasses.dataclass(slots=True)
class RefCountEntry:
    # Name of the function.
    name: str
    # List of (argument name, type, refcount effect) tuples.
    # (Currently not used. If it was, a dataclass might work better.)
    args: list = dataclasses.field(default_factory=list)
    # Return type of the function.
    result_type: str = ""
    # Reference count effect for the return value.
    result_refs: int | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ThreadSafetyEntry:
    # Name of the function.
    name: str
    # Thread safety level.
    # One of: 'incompatible', 'compatible', 'safe'.
    level: str


@dataclasses.dataclass(frozen=True, slots=True)
class StableABIEntry:
    # Kind of the object.
    # Source: [<kind>.<name>] in stable_abi.toml.
    kind: str
    # Name of the object.
    # Source: [<kind>.<name>] in stable_abi.toml.
    name: str
    # Version when the object was added to the stable ABI.
    # (Source: [<item_kind>.*.added] in stable_abi.toml.
    added: str
    # An explananatory blurb for the ifdef.
    # Source: ``feature_macro.*.doc`` in stable_abi.toml.
    ifdef_note: str
    # Defines how much of the struct is exposed. Only relevant for structs.
    # Source: [<item_kind>.*.struct_abi_kind] in stable_abi.toml.
    struct_abi_kind: str
    # The argument for Py_GetConstant() used to get the object.
    # Source: inverse of [const.*.corresponding_object] in stable_abi.toml.
    getconstant_id: str


def read_refcount_data(refcount_filename: Path) -> dict[str, RefCountEntry]:
    refcount_data = {}
    refcounts = refcount_filename.read_text(encoding="utf8")
    for line in refcounts.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            # blank lines and comments
            continue

        # Each line is of the form
        # function ':' type ':' [param name] ':' [refcount effect] ':' [comment]
        parts = line.split(":", 4)
        if len(parts) != 5:
            raise ValueError(f"Wrong field count in {line!r}")
        function, type, arg, refcount, _comment = parts

        # Get the entry, creating it if needed:
        try:
            entry = refcount_data[function]
        except KeyError:
            entry = refcount_data[function] = RefCountEntry(function)
        if not refcount or refcount == "null":
            refcount = None
        else:
            refcount = int(refcount)
        # Update the entry with the new parameter
        # or the result information.
        if arg:
            entry.args.append((arg, type, refcount))
        else:
            entry.result_type = type
            entry.result_refs = refcount

    return refcount_data


def read_stable_abi_data(stable_abi_file: Path) -> dict[str, StableABIEntry]:
    stable_abi_data = {}
    with open(stable_abi_file, encoding="utf8") as fp:
        for record in csv.DictReader(fp):
            name = record["name"]
            stable_abi_data[name] = StableABIEntry(**record)

    return stable_abi_data


_VALID_THREADSAFETY_LEVELS = frozenset({
    "incompatible",
    "compatible",
    "distinct",
    "shared",
    "atomic",
})


def read_threadsafety_data(
    threadsafety_filename: Path,
) -> dict[str, ThreadSafetyEntry]:
    threadsafety_data = {}
    for line in threadsafety_filename.read_text(encoding="utf8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Each line is of the form: function_name : level : [comment]
        parts = line.split(":", 2)
        if len(parts) < 2:
            raise ValueError(f"Wrong field count in {line!r}")
        name, level = parts[0].strip(), parts[1].strip()
        if name in threadsafety_data:
            raise ValueError(f"Duplicate thread safety entry for {name!r}")
        if level not in _VALID_THREADSAFETY_LEVELS:
            raise ValueError(
                f"Unknown thread safety level {level!r} for {name!r}. "
                f"Valid levels: {sorted(_VALID_THREADSAFETY_LEVELS)}"
            )
        threadsafety_data[name] = ThreadSafetyEntry(name=name, level=level)
    return threadsafety_data


def purge_annotations(
    app: Sphinx, env: BuildEnvironment, docname: str
) -> None:
    env.domaindata["c_annotations"]["threadsafety_by_doc"].pop(docname, None)


def merge_annotations(
    app: Sphinx,
    env: BuildEnvironment,
    docnames: Set[str],
    other: BuildEnvironment,
) -> None:
    annotated = env.domaindata["c_annotations"]["threadsafety_by_doc"]
    other_annotated = other.domaindata["c_annotations"]["threadsafety_by_doc"]
    for docname in docnames:
        if docname in other_annotated:
            annotated[docname] = other_annotated[docname]


def validate_threadsafety_data(app: Sphinx, env: BuildEnvironment) -> None:
    state = env.domaindata["c_annotations"]
    unused = set(state["threadsafety_data"])
    for names in state["threadsafety_by_doc"].values():
        unused.difference_update(names)
    if unused:
        raise ValueError(
            f"{app.config.threadsafety_file}: unused thread safety entries: "
            f"{', '.join(sorted(unused))}. Only the first signature of a "
            "C function or macro directive can be annotated."
        )


def add_annotations(app: Sphinx, doctree: nodes.document) -> None:
    state = app.env.domaindata["c_annotations"]
    refcount_data = state["refcount_data"]
    stable_abi_data = state["stable_abi_data"]
    threadsafety_data = state["threadsafety_data"]
    annotated = state["threadsafety_by_doc"]
    for node in doctree.findall(addnodes.desc_content):
        par = node.parent
        if par["domain"] != "c":
            continue
        if not par[0].get("ids", None):
            continue
        name = par[0]["ids"][0].removeprefix("c.")
        objtype = par["objtype"]

        # Thread safety annotation — inserted first so it appears last (bottom-most)
        # among all annotations.
        if objtype in {"function", "macro"}:
            app.env.note_dependency(app.config.threadsafety_file)
            if entry := threadsafety_data.get(name):
                node.insert(0, _threadsafety_annotation(entry.level))
                annotated.setdefault(app.env.docname, set()).add(name)

        # Stable ABI annotation.
        if record := stable_abi_data.get(name):
            record_object_types = ABI_KIND_TO_OBJECT_TYPES[record.kind]
            if objtype not in record_object_types:
                msg = (
                    f"Object type mismatch in limited API annotation for {name}: "
                    f"{objtype!r} not in {record_object_types!r}"
                )
                raise ValueError(msg)

            # Skip the note if any ancestor has 'omit-stable-abi-notes'
            # in a 'c_annotations' attribute.
            ancestor = node
            while ancestor:
                if 'omit-stable-abi-notes' in ancestor.get(
                    'c_annotations',
                    [],
                ):
                    break
                ancestor = ancestor.parent
            else:
                # no skip; add the annotation
                annotation = _stable_abi_annotation(record)
                node.insert(0, annotation)

        # Unstable API annotation.
        if name.startswith("PyUnstable"):
            annotation = _unstable_api_annotation()
            node.insert(0, annotation)

        # Return value annotation
        if objtype != "function":
            continue
        if name not in refcount_data:
            continue
        entry = refcount_data[name]
        if not entry.result_type.endswith("Object*"):
            continue
        annotation = _return_value_annotation(entry.result_refs)
        node.insert(0, annotation)


def _stable_abi_annotation(
    record: StableABIEntry,
    is_corresponding_slot: bool = False,
) -> nodes.emphasis:
    """Create the Stable ABI annotation.

    These have two forms:
      Part of the `Stable ABI <link>`_.
      Part of the `Stable ABI <link>`_ since version X.Y.
    For structs, there's some more info in the message:
      Part of the `Limited API <link>`_ (as an opaque struct).
      Part of the `Stable ABI <link>`_ (including all members).
      Part of the `Limited API <link>`_ (Only some members are part
          of the stable ABI.).
    ... all of which can have "since version X.Y" appended.
    """
    stable_added = record.added

    ref_node = addnodes.pending_xref(
        "Stable ABI",
        refdomain="std",
        reftarget="stable",
        reftype="ref",
        refexplicit="False",
    )
    ref_node += nodes.Text(sphinx_gettext("Stable ABI"))

    emph_node = nodes.emphasis('', '', classes=["stableabi"])

    if is_corresponding_slot:
        # See CorrespondingTypeSlot below
        id_ref_node = addnodes.pending_xref(
            "slot ID",
            refdomain="c",
            reftarget="PyType_Slot",
            reftype="type",
            refexplicit="True",
        )
        id_ref_node += nodes.Text(sphinx_gettext("slot ID"))

        message = sphinx_gettext("The corresponding")
        emph_node += nodes.Text(" " + message + " ")
        emph_node += id_ref_node
        emph_node += nodes.Text(" ")
        emph_node += nodes.literal(record.name, record.name)
        message = sphinx_gettext("is part of the")
    elif record.kind == "macro":
        # Macros are not part of the ABI
        message = sphinx_gettext(
            "This macro is available when compiling for the"
        )
    else:
        message = sphinx_gettext("Part of the")
    emph_node += nodes.Text(" " + message + " ")
    ref_node = addnodes.pending_xref(
        "Stable ABI",
        refdomain="std",
        reftarget="stable",
        reftype="ref",
        refexplicit="False",
    )
    ref_node += nodes.Text(sphinx_gettext("Stable ABI"))
    emph_node += ref_node
    struct_abi_kind = record.struct_abi_kind
    if struct_abi_kind == "opaque":
        emph_node += nodes.Text(" " + sphinx_gettext("(as an opaque struct)"))
    elif struct_abi_kind == "full-abi":
        emph_node += nodes.Text(
            " " + sphinx_gettext("(including all members)")
        )
    elif struct_abi_kind in {"members", "abi3t-opaque"}:
        emph_node += nodes.Text(" " + sphinx_gettext("(see below)"))
    if record.ifdef_note:
        emph_node += nodes.Text(f" {record.ifdef_note}")
    if stable_added == "3.2":
        # Stable ABI was introduced in 3.2.
        pass
    else:
        emph_node += nodes.Text(
            " " + sphinx_gettext("since version %s") % stable_added
        )
    emph_node += nodes.Text(".")

    if record.getconstant_id:
        # Add a note like:
        #     When compiling for the Stable ABI 3.16 and above, defined as
        #     Py_GetConstantBorrowed(Py_CONSTANT_xyz).
        gcb_ref_node = addnodes.pending_xref(
            "Py_GetConstantBorrowed",
            refdomain="c",
            reftarget="Py_GetConstantBorrowed",
            reftype="type",
            refexplicit="True",
        )
        gcb_ref_node += nodes.literal(
            "Py_GetConstantBorrowed",
            "Py_GetConstantBorrowed",
        )
        macro_ref_node = addnodes.pending_xref(
            record.getconstant_id,
            refdomain="c",
            reftarget=record.getconstant_id,
            reftype="data",
            refexplicit="True",
        )
        macro_ref_node += nodes.literal(
            record.getconstant_id,
            record.getconstant_id,
        )

        message = sphinx_gettext("When compiling for the Stable ABI")
        emph_node += nodes.Text(" " + message + " ")
        # Constants for objects that are part of Stable ABI were
        # added in 3.16. For new ones, only the constant should be added to
        # Limited API, so we hardcode 3.16 here.
        # See Tools/stable_abi.py.
        emph_node += nodes.Text("3.16")
        message = sphinx_gettext("and above, defined as a macro that calls")
        emph_node += nodes.Text(" " + message + " ")
        lit_node = nodes.literal("", "")
        lit_node += gcb_ref_node
        lit_node += nodes.Text("(")
        lit_node += macro_ref_node
        lit_node += nodes.Text(")")
        emph_node += lit_node
        emph_node += nodes.Text(".")

    return emph_node


def _unstable_api_annotation() -> nodes.admonition:
    ref_node = addnodes.pending_xref(
        "Unstable API",
        nodes.Text(sphinx_gettext("Unstable API")),
        refdomain="std",
        reftarget="unstable-c-api",
        reftype="ref",
        refexplicit="False",
    )
    emph_node = nodes.emphasis(
        "This is ",
        sphinx_gettext("This is") + " ",
        ref_node,
        nodes.Text(
            sphinx_gettext(
                ". It may change without warning in minor releases."
            )
        ),
    )
    return nodes.admonition(
        "",
        emph_node,
        classes=["unstable-c-api", "warning"],
    )


def _threadsafety_annotation(level: str) -> nodes.emphasis:
    match level:
        case "incompatible":
            display = sphinx_gettext("Not safe to call from multiple threads")
            reftarget = "threadsafety-level-incompatible"
        case "compatible":
            display = sphinx_gettext(
                "Safe to call from multiple threads"
                " with external synchronization only"
            )
            reftarget = "threadsafety-level-compatible"
        case "distinct":
            display = sphinx_gettext(
                "Safe to call without external synchronization"
                " on distinct objects"
            )
            reftarget = "threadsafety-level-distinct"
        case "shared":
            display = sphinx_gettext(
                "Safe for concurrent use on the same object"
            )
            reftarget = "threadsafety-level-shared"
        case "atomic":
            display = sphinx_gettext("Atomic")
            reftarget = "threadsafety-level-atomic"
        case _:
            raise AssertionError(f"Unknown thread safety level {level!r}")
    ref_node = addnodes.pending_xref(
        display,
        nodes.Text(display),
        refdomain="std",
        reftarget=reftarget,
        reftype="ref",
        refexplicit="True",
    )
    prefix = " " + sphinx_gettext("Thread safety:") + " "
    classes = ["threadsafety", f"threadsafety-{level}"]
    return nodes.emphasis(
        "", prefix, ref_node, nodes.Text("."), classes=classes
    )


def _return_value_annotation(result_refs: int | None) -> nodes.emphasis:
    classes = ["refcount"]
    if result_refs is None:
        rc = sphinx_gettext("Return value: Always NULL.")
        classes.append("return_null")
    elif result_refs:
        rc = sphinx_gettext("Return value: New reference.")
        classes.append("return_new_ref")
    else:
        rc = sphinx_gettext("Return value: Borrowed reference.")
        classes.append("return_borrowed_ref")
    return nodes.emphasis(rc, rc, classes=classes)


class LimitedAPIList(SphinxDirective):
    has_content = False
    required_arguments = 0
    optional_arguments = 0
    final_argument_whitespace = False

    def run(self) -> list[nodes.Node]:
        state = self.env.domaindata["c_annotations"]
        content = [
            f"* :c:{ABI_KIND_TO_ROLE[record.kind]}:`{record.name}`"
            for record in state["stable_abi_data"].values()
        ]
        node = nodes.Element()
        node.document = self.state.document
        self.state.nested_parse(StringList(content), 0, node)
        return node.children


class VersionHexCheatsheet(SphinxDirective):
    """Show results of Py_PACK_VERSION(3, x) for a few relevant Python versions

    This is useful for defining version before Python.h is included.
    It should auto-update with the version being documented, so it must be an
    extension.
    """

    has_content = False
    required_arguments = 0
    optional_arguments = 0
    final_argument_whitespace = True

    def run(self) -> list[nodes.Node]:
        content = [
            ".. code-block:: c",
            "",
        ]
        current_minor = int(self.config.version.removeprefix('3.'))
        for minor in range(current_minor - 5, current_minor + 1):
            value = (3 << 24) | (minor << 16)
            content.append(f'    {value:#x}  /* Py_PACK_VERSION(3,{minor}) */')
        node = nodes.paragraph()
        self.state.nested_parse(StringList(content), 0, node)
        return [node]


class CorrespondingTypeSlot(SphinxDirective):
    """Type slot annotations

    Docs for these are with the corresponding field, for example,
    "Py_tp_repr" is documented under "PyTypeObject.tp_repr", with
    only a stable ABI note mentioning "Py_tp_repr" (and linking to
    docs on how this works).

    If there is no corresponding field, these should be documented as normal
    macros.
    """

    has_content = False

    required_arguments = 1
    optional_arguments = 0

    def run(self) -> list[nodes.Node]:
        name = self.arguments[0]
        state = self.env.domaindata["c_annotations"]
        stable_abi_data = state["stable_abi_data"]

        try:
            record = stable_abi_data[name]
        except LookupError as err:
            raise LookupError(
                f"{name} is not part of stable ABI. "
                + "Document it as `c:macro::` rather than "
                + "`corresponding-type-slot::`."
            ) from err

        annotation = _stable_abi_annotation(record, is_corresponding_slot=True)

        node = nodes.paragraph()
        content = [
            ".. c:namespace:: NULL",
            "",
            ".. c:macro:: " + name,
            "   :no-typesetting:",
        ]
        self.state.nested_parse(StringList(content), 0, node)
        node.insert(0, annotation)
        return [node]


class StableABINote(SphinxDirective):
    """A manual Stable ABI note

    Normally, notes are auto-generated.
    This directive allows adding a similarly styled note manually.
    Pair with omit-stable-abi-notes to override the automatic generation.
    """

    has_content = True

    def run(self) -> list[nodes.Node]:
        self.assert_has_content()
        nodes = self.parse_content_to_nodes()
        for node in nodes:
            node.setdefault("classes", []).append('stableabi')
        return nodes


class OmitStableABINotes(SphinxDirective):
    """A block where automatic Stable ABI notes are not generated

    Normally used for dense lists/tables of definitions, where individual notes
    are omitted and the whole block has a common manual note.
    """

    has_content = True

    def run(self) -> list[nodes.Node]:
        self.assert_has_content()
        nodes = self.parse_content_to_nodes()
        for node in nodes:
            node.setdefault("c_annotations", []).append(
                'omit-stable-abi-notes',
            )
        return nodes


def init_annotations(app: Sphinx) -> None:
    # Using domaindata is a bit hack-ish,
    # but allows storing state without a global variable or closure.
    state = app.env.domaindata.setdefault("c_annotations", {})
    # Keep annotations from unchanged documents across incremental builds.
    state.setdefault("threadsafety_by_doc", {})
    state["refcount_data"] = read_refcount_data(
        Path(app.srcdir, app.config.refcount_file)
    )
    state["stable_abi_data"] = read_stable_abi_data(
        Path(app.srcdir, app.config.stable_abi_file)
    )
    state["threadsafety_data"] = read_threadsafety_data(
        Path(app.srcdir, app.config.threadsafety_file)
    )


def setup(app: Sphinx) -> ExtensionMetadata:
    app.add_config_value("refcount_file", "", "env", types={str})
    app.add_config_value("stable_abi_file", "", "env", types={str})
    app.add_config_value("threadsafety_file", "", "env", types={str})
    app.add_directive("limited-api-list", LimitedAPIList)
    app.add_directive("version-hex-cheatsheet", VersionHexCheatsheet)
    app.add_directive("corresponding-type-slot", CorrespondingTypeSlot)
    app.add_directive("omit-stable-abi-notes", OmitStableABINotes)
    app.add_directive("stable-abi-note", StableABINote)
    app.connect("builder-inited", init_annotations)
    app.connect("doctree-read", add_annotations)
    app.connect("env-purge-doc", purge_annotations)
    app.connect("env-merge-info", merge_annotations)
    app.connect("env-updated", validate_threadsafety_data)

    return {
        "version": "1.0",
        "env_version": 1,
        "parallel_read_safe": True,
        "parallel_write_safe": True,
    }
