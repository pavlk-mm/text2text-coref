"""Repair malformed CXML documents."""

from __future__ import annotations

from html import entities
from pathlib import Path
import re


_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}
_PART_RE = re.compile(r"[1-9][0-9]*\|[1-9][0-9]*")


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    name = tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1].lower()
    if name == "document":
        return "doc"
    return name


def _append_text(parent, text: str | None) -> None:
    if not text:
        return
    if len(parent) == 0:
        parent.text = (parent.text or "") + text
    else:
        parent[-1].tail = (parent[-1].tail or "") + text


def _escape_entities(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in _XML_ENTITIES or match.group(0).startswith("&#"):
            return match.group(0)
        if name in entities.name2codepoint:
            return chr(entities.name2codepoint[name])
        return "&amp;" + name + ";"

    text = re.sub(r"&(#(?:[xX][0-9A-Fa-f]+|[0-9]+)|[A-Za-z_:][\w.-]*);", replace, text)
    text = re.sub(r"&(?!#(?:[xX][0-9A-Fa-f]+|[0-9]+);|[A-Za-z_:][\w.-]*;)", "&amp;", text)
    return text


def _escape_bare_less_than(text: str) -> str:
    return re.sub(
        r"<(?!(?:/?[A-Za-z_:][\w:.-]*)(?:\s[^<>]*)?>|[!?])",
        "&lt;",
        text,
    )


def _prepare_xml(text: str) -> str:
    if text.startswith("\ufeff"):
        text = text[1:]
    return _escape_bare_less_than(_escape_entities(text))


def _copy_attribute(source, target, name: str) -> None:
    value = _get_attribute(source, name)
    if value is not None:
        target.set(name, value)


def _get_attribute(source, name: str) -> str | None:
    value = source.get(name)
    if value is not None:
        return value
    for attribute_name, attribute_value in source.attrib.items():
        if attribute_name.rsplit("}", 1)[-1].lower() == name:
            return attribute_value
    return None


def _unwrap_unknown(source, destination, allowed: set[str]) -> None:
    _append_text(destination, source.text)
    for child in list(source):
        name = _local_name(child.tag)
        if name == "dataset" and destination.tag.lower() == "dataset":
            _normalize_container(child, destination, allowed)
        elif name in allowed:
            _append_known(child, destination)
        else:
            _unwrap_unknown(child, destination, allowed)
        _append_text(destination, child.tail)


def _normalize_container(source, destination, allowed: set[str]) -> None:
    _append_text(destination, source.text)
    for child in list(source):
        name = _local_name(child.tag)
        if name in allowed:
            _append_known(child, destination)
        elif name == "dataset" and destination.tag.lower() == "dataset":
            _normalize_container(child, destination, allowed)
        else:
            _unwrap_unknown(child, destination, allowed)
        _append_text(destination, child.tail)


def _append_known(source, destination) -> None:
    name = _local_name(source.tag)

    if name == "mention":
        element = __import__("lxml.etree", fromlist=["Element"]).Element("mention")
        _copy_attribute(source, element, "eid")
        part = _get_attribute(source, "part")
        if part is not None and _PART_RE.fullmatch(part):
            element.set("part", part)
        _normalize_container(source, element, {"mention", "empty"})
        destination.append(element)
        return

    if name == "empty":
        element = __import__("lxml.etree", fromlist=["Element"]).Element("empty")
        _copy_attribute(source, element, "form")
        destination.append(element)
        return

    if name == "sb":
        element = __import__("lxml.etree", fromlist=["Element"]).Element("sb")
        _copy_attribute(source, element, "id")
        destination.append(element)
        if len(source) or source.text:
            _normalize_container(source, destination, {"mention", "empty"})
        return

    if name == "doc":
        element = __import__("lxml.etree", fromlist=["Element"]).Element("doc")
        _copy_attribute(source, element, "id")
        _normalize_container(source, element, {"sb", "mention", "empty"})
        destination.append(element)
        return


def repair_cxml_string(text: str) -> str:
    """Return a repaired, schema-compatible CXML XML string."""
    try:
        from lxml import etree
    except ImportError as error:
        raise ImportError(
            "CXML repair requires lxml. Install dependencies with 'pip install lxml'."
        ) from error

    prepared = _prepare_xml(text)
    parser = etree.XMLParser(
        recover=True,
        resolve_entities=False,
        huge_tree=True,
        no_network=True,
    )
    try:
        root = etree.fromstring(prepared.encode("utf-8"), parser)
    except (etree.XMLSyntaxError, ValueError):
        root = etree.Element("dataset")

    if root is None:
        root = etree.Element("dataset")

    repaired = etree.Element("dataset")
    root_name = _local_name(root.tag)

    if root_name == "dataset":
        _copy_attribute(root, repaired, "id")
        _normalize_container(root, repaired, {"doc", "sb", "mention", "empty"})
    elif root_name == "doc":
        _append_known(root, repaired)
    elif root_name in {"sb", "mention", "empty"}:
        _append_known(root, repaired)
    else:
        _unwrap_unknown(root, repaired, {"doc", "sb", "mention", "empty"})

    return etree.tostring(
        repaired,
        encoding="UTF-8",
        xml_declaration=True,
        pretty_print=False,
    ).decode("utf-8")


def repair_cxml(input_data: str | bytes | bytearray | Path, output_filename: str | Path | None = None) -> str:
    """Repair CXML text or a CXML file.

    If input_data is a path-like value or an existing file name, its contents are
    repaired. Otherwise it is treated as XML text. If output_filename is given,
    the repaired text is written there.
    """
    if isinstance(input_data, (bytes, bytearray)):
        text = bytes(input_data).decode("utf-8-sig")
    elif isinstance(input_data, Path):
        text = input_data.read_text(encoding="utf-8-sig")
    elif isinstance(input_data, str):
        if "<" in input_data:
            text = input_data
        else:
            path = Path(input_data)
            if path.is_file():
                text = path.read_text(encoding="utf-8-sig")
            else:
                text = input_data
    else:
        raise TypeError("CXML input must be text, bytes, or a path")

    repaired = repair_cxml_string(text)
    if output_filename is not None:
        Path(output_filename).write_text(repaired, encoding="utf-8")
    return repaired


def repair_cxml_file(filename: str | Path, output_filename: str | Path | None = None) -> str:
    """Repair a CXML file, overwriting it by default."""
    path = Path(filename)
    repaired = repair_cxml(path)
    destination = Path(output_filename) if output_filename is not None else path
    destination.write_text(repaired, encoding="utf-8")
    return repaired


def repair_malformed_cxml(text: str) -> str:
    """Compatibility alias for repair_cxml_string."""
    return repair_cxml_string(text)


def validate_cxml(text: str | bytes | Path, schema_filename: str | Path | None = None) -> bool:
    """Validate repaired CXML against cxml_free.xsd."""
    try:
        from lxml import etree
    except ImportError as error:
        raise ImportError("CXML validation requires lxml.") from error

    if isinstance(text, Path):
        xml_bytes = text.read_bytes()
    elif isinstance(text, bytes):
        xml_bytes = text
    else:
        xml_bytes = text.encode("utf-8")

    if schema_filename is None:
        schema_filename = Path(__file__).resolve().parents[2] / "cxml_free.xsd"
    schema_doc = etree.parse(str(schema_filename))
    schema = etree.XMLSchema(schema_doc)
    return schema.validate(etree.fromstring(xml_bytes))
