from collections import defaultdict
import logging
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

import udapi
from udapi.block.corefud.movehead import MoveHead
from .convert import remove_empty_node, shift_empty_node, read_data, write_data

logging.basicConfig(format='%(asctime)s - %(levelname)s - %(name)s - %(message)s',
                    datefmt='%m/%d/%Y %H:%M:%S',
                    level=logging.INFO)
logger = logging.getLogger()

MENTION_TAG = "mention"
SENTENCE_BEGIN_TAG = "sb"
DOCUMENT_TAG = "doc"
DATASET_TAG = "dataset"
ENTITY_ID_ATTRIBUTE = "eid"
SUBSPAN_IDX_ATTRIBUTE = "part"
SENTENCE_ID_ATTRIBUTE = "id"
DOCUMENT_ID_ATTRIBUTE = "id"
DATASET_ID_ATTRIBUTE = "id"
EMPTY_TOKEN_TAG = "empty"

BLIND_WITH_EMPTY_NODES_WARNING = "Blind mode is enabled but empty nodes are not ignored."
# The catalog indexes shared subspan objects by mention, start token, and end
# token. Keeping one object in each index lets crossing spans be split without
# the indexes getting out of sync.


class XmlMentionSubspan:
    part: int
    total_parts: int
    start: int | float
    end: int | float
    subspan: udapi.core.coref.CorefMention

    def __init__(self, subspan: udapi.core.coref.CorefMentionSubspan):
        self.subspan = subspan
        self.start = subspan.words[0].ord
        self.end = subspan.words[-1].ord
        self.part = self._parse_subspan_id(subspan.subspan_id)
        self.total_parts = len(subspan.mention._subspans())

    def _parse_subspan_id(self, subspan_id: str = None) -> int:
        """
        Parses the subspan ID in form '[part/total_parts]' and returns it as an integer.

        Parameters:
            subspan_id: The subspan ID string in the form '[part/total_parts]'. If None, uses 1.

        Returns:
            The subspan ID as an integer.
        """
        if isinstance(subspan_id, str) and len(subspan_id) > 0:
            return int(subspan_id[1:-1].split("/")[0])
        return 1

    @property
    def mention(self) -> udapi.core.coref.CorefMention:
        return self.subspan.mention

    @property
    def eid(self) -> int:
        return self.mention.entity.eid

    @property
    def head(self) -> int | float:
        return self.subspan.mention.head.ord

    def contains_head(self) -> bool:
        return self.start <= self.head <= self.end

    def get_start_tag(self, reduced: bool = False, include_eid: bool = True, eid: int = None):
        if reduced and not self.contains_head():
            return ""

        attributes = []
        if include_eid:
            entity_id = quoteattr(str(eid or self.eid))
            attributes.append(f"{ENTITY_ID_ATTRIBUTE}={entity_id}")
        if not reduced and self.total_parts > 1:
            part = quoteattr(f"{self.part}|{self.total_parts}")
            attributes.append(f"{SUBSPAN_IDX_ATTRIBUTE}={part}")

        attribute_text = f" {' '.join(attributes)}" if attributes else ""
        return f"<{MENTION_TAG}{attribute_text}>"

    def get_end_tag(self, reduced: bool = False):
        if reduced and not self.contains_head():
            return ""
        return f'</{MENTION_TAG}>'

    def _pseudosplit_at(
        self,
        ord: int | float,
        next_ord: int | float | None = None,
    ) -> tuple["XmlMentionSubspan", "XmlMentionSubspan"]:
        """
        Split this subspan after ``ord`` without changing the source mention.

        Args:
            ord: Ordinal of the last word in the left-hand subspan.
            next_ord: Ordinal of the first word in the right-hand subspan.
        Returns:
            A tuple containing the left-hand (this) and right-hand subspans after the split.
        """
        if ord < self.start or ord >= self.end:
            raise ValueError("Index out of range for splitting subspan.")

        right = XmlMentionSubspan(self.subspan)
        self.end = ord
        right.start = ord + 1 if next_ord is None else next_ord
        right.total_parts = self.total_parts
        right.part = self.part
        return self, right

    def __lt__(self, other):
        return (self.start, -self.end, self.head, self.eid) < (other.start, -other.end, other.head, other.eid)

    def __eq__(self, other):
        return self is other

    def __hash__(self):
        return id(self)


class XmlSubspanCatalog:
    def __init__(self, reduce_discontinuous_mentions=False):
        self.reduce_discontinuous_mentions = reduce_discontinuous_mentions
        self._by_mention = defaultdict(set)
        self._by_start = defaultdict(set)
        self._by_end = defaultdict(set)

    def _add_subspan(self, subspan: XmlMentionSubspan):
        if self.reduce_discontinuous_mentions and not subspan.contains_head():
            return
        self._by_mention[subspan.mention].add(subspan)
        self._by_start[subspan.start].add(subspan)
        self._by_end[subspan.end].add(subspan)

    def add_mention(self, mention: udapi.core.coref.CorefMention):
        for s in mention._subspans():
            subspan = XmlMentionSubspan(s)
            self._add_subspan(subspan)

    def get_by_mention(self, mention: udapi.core.coref.CorefMention) -> list[XmlMentionSubspan]:
        return sorted(self._by_mention[mention])

    def get_by_start(self, start: int | float) -> list[XmlMentionSubspan]:
        return sorted(self._by_start[start])

    def get_by_end(self, end: int | float) -> list[XmlMentionSubspan]:
        return sorted(self._by_end[end], reverse=True)

    def split_subspan_at(
        self,
        subspan: XmlMentionSubspan,
        word_ord: int | float,
        next_word_ord: int | float | None = None,
    ) -> tuple["XmlMentionSubspan", "XmlMentionSubspan"]:
        if subspan.mention not in self._by_mention:
            raise ValueError("Subspan's mention not found in catalog.")
        if subspan not in self._by_mention[subspan.mention]:
            raise ValueError("Subspan not found in catalog.")

        old_end = subspan.end
        subspan, right = subspan._pseudosplit_at(word_ord, next_word_ord)

        self._by_end[old_end].discard(subspan)
        self._by_end[subspan.end].add(subspan)
        self._add_subspan(right)

        mention_subspans = self.get_by_mention(subspan.mention)
        total_parts = len(mention_subspans)
        for part, mention_subspan in enumerate(mention_subspans, start=1):
            mention_subspan.part = part
            mention_subspan.total_parts = total_parts

        return subspan, right

class XmlSentenceSerializer:
    def __init__(
        self,
        entity_ids: dict = None,
        include_empty_node_forms: bool = True,
        mark_mentions: bool = True,
        reduce_discontinuous_mentions: bool = True,
        include_entity_ids: bool = True,
        sequential_entity_ids: bool = True,
    ):
        self._subspan_stack = []
        self._catalog = XmlSubspanCatalog(reduce_discontinuous_mentions)
        self._nodes = []

        self._mark_mentions = mark_mentions
        self._include_empty_node_forms = include_empty_node_forms
        self._reduce_discontinuous_mentions = reduce_discontinuous_mentions
        self._include_entity_ids = include_entity_ids
        self._sequential_entity_ids = sequential_entity_ids
        self._entity_ids = entity_ids

    def add_node(self, node: udapi.core.node.Node):
        self._nodes.append(node)
        if not self._mark_mentions:
            return

        # Add each mention once, when its first word is visited.
        for mention in node.coref_mentions:
            if mention.words[0] is node:
                if self._sequential_entity_ids and self._entity_ids is not None:
                    if mention.entity not in self._entity_ids:
                        self._entity_ids[mention.entity] = len(self._entity_ids) + 1
                self._catalog.add_mention(mention)

        for subspan in self._catalog.get_by_start(node.ord):
            self._subspan_stack.append(subspan)

        # Close inner spans first so ordinary nested mentions remain well formed.
        # get_by_end returns subspans that end at this node, in the reverse order of their start positions.
        for subspan in self._catalog.get_by_end(node.ord):
            if not self._subspan_stack:
                raise ValueError("Closing subspan has no corresponding opening subspan.")

            # XML cannot represent crossing spans, so split open spans that
            # would otherwise prevent this mention from closing.
            while subspan is not self._subspan_stack[-1]:
                subspan_to_split = self._subspan_stack.pop()
                next_node = node.next_node
                if next_node is None:
                    raise ValueError("Cannot split subspan at the end of the sentence.")
                self._catalog.split_subspan_at(subspan_to_split, node.ord, next_node.ord)
            self._subspan_stack.pop()

    def build(self):
        output = []
        for node in self._nodes:
            serialized_node = []

            if self._mark_mentions:
                for subspan in self._catalog.get_by_start(node.ord):
                    eid = None
                    if self._entity_ids is not None:
                        eid = self._entity_ids.get(subspan.mention.entity)
                    serialized_node.append(
                        subspan.get_start_tag(
                            self._reduce_discontinuous_mentions,
                            self._include_entity_ids,
                            eid=eid,
                        )
                    )

            if node.is_empty():
                form = _serialize_empty_node(node, self._include_empty_node_forms)
            else:
                form = escape(str(node.form))
            serialized_node.append(form)

            if self._mark_mentions:
                for subspan in self._catalog.get_by_end(node.ord):
                    serialized_node.append(
                        subspan.get_end_tag(self._reduce_discontinuous_mentions)
                    )
            output.append("".join(serialized_node))

        if self._subspan_stack:
            raise ValueError("Unclosed subspans remain in the stack.")

        return " ".join(output)


def _write_xml_header(f):
    f.write('<?xml version="1.0" encoding="UTF-8"?>\n')


def _write_dataset_start(f, dataset_id: str, include_dataset_ids: bool):
    if include_dataset_ids:
        f.write(f'<{DATASET_TAG} {DATASET_ID_ATTRIBUTE}={quoteattr(str(dataset_id))}>\n')
    else:
        f.write(f'<{DATASET_TAG}>\n')


def _write_dataset_end(f):
    f.write(f'</{DATASET_TAG}>\n')


def _write_document_start(f, doc_id: str, include_document_ids: bool):
    if include_document_ids:
        f.write(f'<{DOCUMENT_TAG} {DOCUMENT_ID_ATTRIBUTE}={quoteattr(str(doc_id))}>\n')
    else:
        f.write(f'<{DOCUMENT_TAG}>\n')


def _write_document_end(f):
    f.write(f'</{DOCUMENT_TAG}>\n')


def _write_sentence_begin(f, sent_id: str, include_sentence_ids: bool):
    if include_sentence_ids:
        f.write(f'<{SENTENCE_BEGIN_TAG} {SENTENCE_ID_ATTRIBUTE}={quoteattr(str(sent_id))}/>')
    else:
        f.write(f'<{SENTENCE_BEGIN_TAG}/>')


def _serialize_empty_node(node, include_empty_node_forms: bool):
    if include_empty_node_forms:
        return f'<{EMPTY_TOKEN_TAG} form={quoteattr(str(node.form))}/>'
    else:
        return f'<{EMPTY_TOKEN_TAG}/>'


def _process_sentence(
    root: udapi.core.root.Root,
    entity_ids: dict,
    solve_empty_nodes: bool = True,
    include_empty_node_forms: bool = True,
    mark_mentions: bool = True,
    reduce_discontinuous_mentions: bool = True,
    include_entity_ids: bool = True,
    sequential_entity_ids: bool = True,
):
    nodes = root.descendants_and_empty if solve_empty_nodes else root.descendants
    sentence_serializer = XmlSentenceSerializer(
        mark_mentions=mark_mentions,
        include_empty_node_forms=include_empty_node_forms,
        reduce_discontinuous_mentions=reduce_discontinuous_mentions,
        include_entity_ids=include_entity_ids,
        sequential_entity_ids=sequential_entity_ids,
        entity_ids=entity_ids
    )
    for node in nodes:
        sentence_serializer.add_node(node)
    serialized_sentence = sentence_serializer.build()
    return serialized_sentence


def _shift_empty_nodes(doc):
    for node in doc.nodes_and_empty:
        if node.is_empty():
            shift_empty_node(node)


def convert_conllu_to_cxml(
    docs,
    output_file: str,
    dataset_id: str,
    solve_empty_nodes: bool = True,
    include_empty_node_forms: bool = True,
    mark_mentions: bool = True,
    reduce_discontinuous_mentions: bool = False,
    mark_sentence_begins: bool = True,
    mark_documents: bool = True,
    include_entity_ids: bool = True,
    sequential_entity_ids: bool = True,
    include_sentence_ids: bool = True,
    include_document_ids: bool = True,
    include_dataset_ids: bool = True,
    write_header: bool = True,
) -> None:
    def open_output_file(output_file):
        if output_file == "-":
            import sys
            from contextlib import nullcontext
            return nullcontext(sys.stdout)
        return open(output_file, "w", encoding="utf-8")

    with open_output_file(output_file) as output:
        if write_header:
            _write_xml_header(output)
        _write_dataset_start(output, dataset_id, include_dataset_ids=include_dataset_ids)

        for doc in docs:
            entity_ids = {}
            if mark_documents:
                doc_id = doc.bundles[0].get_tree().newdoc
                _write_document_start(output, doc_id, include_document_ids=include_document_ids)
            if solve_empty_nodes:
                _shift_empty_nodes(doc)
            for sentence_tree in doc.trees:
                if mark_sentence_begins:
                    _write_sentence_begin(
                        output,
                        sentence_tree.sent_id,
                        include_sentence_ids=include_sentence_ids,
                    )
                serialized_sentence = _process_sentence(
                    sentence_tree,
                    entity_ids=entity_ids,
                    solve_empty_nodes=solve_empty_nodes,
                    include_empty_node_forms=include_empty_node_forms,
                    mark_mentions=mark_mentions,
                    reduce_discontinuous_mentions=reduce_discontinuous_mentions,
                    include_entity_ids=include_entity_ids,
                    sequential_entity_ids=sequential_entity_ids
                )
                output.write(serialized_sentence)
                output.write("\n")
            if mark_documents:
                _write_document_end(output)
        _write_dataset_end(output)


def convert_conllu_file_to_cxml(
    filename: str,
    output_filename: str | None = None,
    dataset_id: str | None = None,
    no_empty_nodes: bool = False,
    original_ids: bool = False,
    blind: bool = False,
    reduce_discontinuous: bool = False,
    no_empty_node_form: bool = False,
    no_documents: bool = False,
    no_sentence_boundaries: bool = False,
    no_entity_ids: bool = False,
    sentence_ids: bool = False,
    doc_ids: bool = False,
    no_header: bool = False
) -> None:
    include_dataset_ids = bool(dataset_id)
    if dataset_id is True:
        dataset_id = filename.replace(".conllu", "")
    if not output_filename:
        output_filename = filename.replace(".conllu", ".cxml")
    if blind and not no_empty_nodes:
        logger.warning(BLIND_WITH_EMPTY_NODES_WARNING)
    docs = read_data(filename)

    convert_conllu_to_cxml(
        docs,
        output_file=output_filename,
        dataset_id=dataset_id,
        solve_empty_nodes=not no_empty_nodes,
        include_empty_node_forms=not no_empty_node_form,
        mark_mentions=not blind,
        reduce_discontinuous_mentions=reduce_discontinuous,
        mark_sentence_begins=not no_sentence_boundaries,
        mark_documents=not no_documents,
        include_entity_ids=not no_entity_ids,
        sequential_entity_ids=not original_ids,
        include_sentence_ids=sentence_ids,
        include_document_ids=doc_ids,
        include_dataset_ids=include_dataset_ids,
        write_header=not no_header
    )


def read_cxml_data(filename: str) -> ET.Element:
    """Parse a CXML file and return its root element."""
    return ET.parse(filename).getroot()


def _cxml_events(element):
    """Yield tokens and mention boundaries in document order."""
    if element.text:
        yield from (("word", word) for word in element.text.split())
    for child in element:
        if child.tag == MENTION_TAG:
            yield "start", child
            yield from _cxml_events(child)
            yield "end", child
        elif child.tag == EMPTY_TOKEN_TAG:
            yield "empty", child.get("form")
        elif child.tag == SENTENCE_BEGIN_TAG:
            yield "sentence", None
        if child.tail:
            yield from (("word", word) for word in child.tail.split())


def write_conllu_data(cxml: ET.Element, skeleton, output_filename: str) -> None:
    """Apply CXML mentions and empty nodes to the CoNLL-U skeleton."""
    move_head = MoveHead()
    for cxml_doc, doc in zip(cxml.findall(DOCUMENT_TAG), skeleton):
        doc._eid_to_entity = {}
        for node in list(doc.nodes_and_empty):
            node.misc["Entity"] = None
            node.misc["Bridge"] = None
            node.misc["SplitAnte"] = None
            if node.is_empty():
                remove_empty_node(node)

        trees = list(doc.trees)
        words = iter(doc.nodes)
        nodes = []
        mentions = []
        open_mentions = []
        sentence_index = -1
        previous_node = None

        for event, value in _cxml_events(cxml_doc):
            if event == "sentence":
                sentence_index += 1
                previous_node = None
            elif event == "word":
                node = next(words)
                if sentence_index < 0 or trees[sentence_index] is not node.root:
                    sentence_index = trees.index(node.root)
                previous_node = node
                nodes.append(node)
            elif event == "empty":
                # The root handles a zero node before the first word.
                parent = previous_node if previous_node is not None else trees[max(sentence_index, 0)]
                node = udapi.core.node.Node.create_empty_child(
                    parent, "dep", after=True, form=value if value is not None else "_"
                )
                nodes.append(node)
            elif event == "start":
                open_mentions.append((value, len(nodes)))
            else: # event == "end"
                mention, start = open_mentions.pop()
                if start < len(nodes):
                    mentions.append((mention.get(ENTITY_ID_ATTRIBUTE),
                                     mention.get(SUBSPAN_IDX_ATTRIBUTE),
                                     start, len(nodes)))

        entities = {}
        parts = defaultdict(lambda: defaultdict(list))
        reserved_ids = {eid for eid, _, _, _ in mentions if eid is not None}
        anonymous_id = 0
        for eid, part, start, end in sorted(mentions, key=lambda item: item[2]):
            if eid is None:
                anonymous_id += 1
                while f"cxml{anonymous_id}" in reserved_ids:
                    anonymous_id += 1
                eid = f"cxml{anonymous_id}"
                reserved_ids.add(eid)
            if eid not in entities:
                entities[eid] = doc.create_coref_entity(eid=eid)
            if part:
                part_number, total = map(int, part.split("|"))
                if part_number > total:
                    logger.warning("Invalid CXML mention part %s for entity %s", part, eid)
                    entities[eid].create_mention(words=nodes[start:end])
                else:
                    parts[(eid, nodes[start].root, total)][part_number].append(nodes[start:end])
            else:
                entities[eid].create_mention(words=nodes[start:end])

        # Match repeated parts of the same entity by their order in the sentence.
        mention_ranges = defaultdict(list)
        for (eid, root, total), by_part in parts.items():
            count = max(len(spans) for spans in by_part.values())
            for occurrence in range(count):
                spans = [by_part[part][occurrence] for part in range(1, total + 1)
                         if part in by_part and occurrence < len(by_part[part])]
                if len(spans) == total:
                    start, end = spans[0][0].ord, spans[-1][-1].ord
                    for other_start, other_end in mention_ranges[(eid, root)]:
                        if other_start < start <= other_end < end or start < other_start <= end < other_end:
                            raise ValueError(
                                f"Crossing discontinuous mentions for entity {eid} "
                                "cannot be represented reliably by UDAPI."
                            )
                    mention_ranges[(eid, root)].append((start, end))
                    entities[eid].create_mention(words=[node for span in spans for node in span])
                else:
                    logger.warning("Incomplete CXML mention parts for entity %s", eid)
                    for span in spans:
                        entities[eid].create_mention(words=span)

        udapi.core.coref.store_coref_to_misc(doc)
        move_head.run(doc)

    with open(output_filename, "w", encoding="utf-8") as output_file:
        write_data(skeleton, output_file)


def convert_cxml_file_to_conllu(
    filename: str,
    skeleton_filename: str,
    output_filename: str | None = None,
) -> None:
    """Convert a CXML file to CoNLL-U using a CoNLL-U skeleton."""
    if not output_filename:
        output_filename = filename.replace(".cxml", ".conllu")

    cxml = read_cxml_data(filename)
    skeleton = read_data(skeleton_filename)
    write_conllu_data(cxml, skeleton, output_filename)