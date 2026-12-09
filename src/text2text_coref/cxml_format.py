from collections import defaultdict
import logging
from xml.sax.saxutils import escape, quoteattr

import udapi
from .convert import shift_empty_node, read_data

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

# We need a catalog of all mention subspans.
# For each mention, we create a list of its subspans and we put it in a dictionary with mentions as keys.
# We can do this on a sentence level by iterating over all mentions in the sentence and collecting their subspans.

# So while iterating over sentences, we do this:
# 1. Add all subspans of mentions in the sentence to the catalog.
# 2. For each word in the sentence, check if it is the start or end of any subspan.
# 3. If it is, add it to the relevant list of starting or ending subspans.
#    - these lists are unique for each word in the sentence
# The subspan objects should exist on one place in memory and be referenced from the catalog and the sentence word lists.
# This way, we can manipulate subspans consistently across the sentence and the catalog (if we change any of them, the changes are reflected everywhere).
# Each subspan must reference its mention so that we can change all the other subspans of the same mention when we split one of them.
#    - We need to upate part indices of the subspans when we split them.
#    - We also need to update the total_parts of all subspans.
#    - This will update the catalog as well.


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
        if reduced:
            if self.start <= self.head <= self.end:
                return f'<{MENTION_TAG} {ENTITY_ID_ATTRIBUTE}={quoteattr(str(eid or self.eid))}>' if include_eid else f'<{MENTION_TAG}>'
            return ''
        if self.total_parts == 1:
            return f'<{MENTION_TAG} {ENTITY_ID_ATTRIBUTE}={quoteattr(str(eid or self.eid))}>' if include_eid else f'<{MENTION_TAG}>'
        part_attribute = quoteattr(f"{self.part}|{self.total_parts}")
        if include_eid:
            return f'<{MENTION_TAG} {ENTITY_ID_ATTRIBUTE}={quoteattr(str(eid or self.eid))} {SUBSPAN_IDX_ATTRIBUTE}={part_attribute}>'
        return f'<{MENTION_TAG} {SUBSPAN_IDX_ATTRIBUTE}={part_attribute}>'

    def get_end_tag(self, reduced: bool = False):
        if reduced:
            if self.start <= self.head <= self.end:
                return f'</{MENTION_TAG}>'
            return ''
        return f'</{MENTION_TAG}>'

    def _pseudosplit_at(self, ord: int | float, next_ord: int | float | None = None) -> tuple["XmlMentionSubspan", "XmlMentionSubspan"]:
        """
        Splits the subspan at the given index into two subspans.

        Args:
            ord: The ordinal of the word at which to split the subspan.
            next_ord: The ordinal of the word after the left subspan.

        Returns:
            A tuple containing the left (original) and right subspans after the split.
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
            next_word_ord: int | float | None = None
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
            entity_ids: dict=None,
            include_empty_node_forms: bool=True,
            mark_mentions: bool=True,
            reduce_discontinuous_mentions: bool=True,
            include_entity_ids: bool=True,
            sequential_entity_ids: bool=True,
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

        for mention in node.coref_mentions:
            if mention.words[0] is node:
                if self._sequential_entity_ids and self._entity_ids is not None:
                    if mention.entity not in self._entity_ids:
                        self._entity_ids[mention.entity] = len(self._entity_ids) + 1
                self._catalog.add_mention(mention)

        for subspan in self._catalog.get_by_start(node.ord):
            self._subspan_stack.append(subspan)

        for subspan in self._catalog.get_by_end(node.ord):
            if not self._subspan_stack:
                raise ValueError("Closing subspan has no corresponding opening subspan.")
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
                starting_subspans = self._catalog.get_by_start(node.ord)
                for starting_subspan in starting_subspans:
                    eid = self._entity_ids.get(starting_subspan.mention.entity) if self._entity_ids is not None else None
                    serialized_node.append(starting_subspan.get_start_tag(self._reduce_discontinuous_mentions, self._include_entity_ids, eid=eid))

            form = _serialize_empty_node(node, self._include_empty_node_forms) if node.is_empty() else escape(str(node.form))
            serialized_node.append(form)

            if self._mark_mentions:
                ending_subspans = self._catalog.get_by_end(node.ord)
                for ending_subspan in ending_subspans:
                    serialized_node.append(ending_subspan.get_end_tag(self._reduce_discontinuous_mentions))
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
        solve_empty_nodes: bool=True,
        include_empty_node_forms: bool=True,
        mark_mentions: bool=True,
        reduce_discontinuous_mentions: bool=True,
        include_entity_ids: bool=True,
        sequential_entity_ids: bool=True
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
        solve_empty_nodes: bool=True,
        include_empty_node_forms: bool=True,
        mark_mentions: bool=True,
        reduce_discontinuous_mentions: bool=False,
        mark_sentence_begins: bool=True,
        mark_documents: bool=True,
        include_entity_ids: bool=True,
        sequential_entity_ids: bool=True,
        include_sentence_ids: bool=True,
        include_document_ids: bool=True,
        include_dataset_ids: bool=True,
        write_header: bool=True
    ) -> None:
    with open(output_file, 'w', encoding='utf-8') as f:
        if write_header:
            _write_xml_header(f)
        _write_dataset_start(f, dataset_id, include_dataset_ids=include_dataset_ids)

        for doc in docs:
            entity_ids = {}
            if mark_documents:
                doc_id = doc.bundles[0].get_tree().newdoc
                # TODO: Extract doc_id from the document metadata if available
                _write_document_start(f, doc_id, include_document_ids=include_document_ids)
            if solve_empty_nodes:
                _shift_empty_nodes(doc)
            for sentence_tree in doc.trees:
                if mark_sentence_begins:
                    _write_sentence_begin(f, sentence_tree.sent_id, include_sentence_ids=include_sentence_ids)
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
                f.write(serialized_sentence)
                f.write("\n")
            if mark_documents:
                _write_document_end(f)
        _write_dataset_end(f)

def convert_conllu_file_to_cxml(
        filename: str,
        output_filename: str | None=None,
        dataset_id: str | None=None,
        zero_mentions: bool=False,
        sequential_ids: bool=False,
        blind: bool=False,
        reduce_discontinuous: bool=False,
        no_empty_node_form: bool=False,
        no_documents: bool=False,
        no_sentence_boundaries: bool=False,
        no_entity_ids: bool=False,
        no_sentence_ids: bool=False,
        no_doc_ids: bool=False,
        no_dataset_id: bool=False,
        no_header: bool=False
    ) -> None:
    if not dataset_id:
        dataset_id = filename.replace(".conllu", "")
    if not output_filename:
        output_filename = filename.replace(".conllu", ".cxml")
    docs = read_data(filename)

    convert_conllu_to_cxml(
        docs,
        output_file=output_filename,
        dataset_id=dataset_id,
        solve_empty_nodes=zero_mentions,
        include_empty_node_forms=not no_empty_node_form,
        mark_mentions=not blind,
        reduce_discontinuous_mentions=reduce_discontinuous,
        mark_sentence_begins=not no_sentence_boundaries,
        mark_documents=not no_documents,
        include_entity_ids=not no_entity_ids,
        sequential_entity_ids=sequential_ids,
        include_sentence_ids=not no_sentence_ids,
        include_document_ids=not no_doc_ids,
        include_dataset_ids=not no_dataset_id,
        write_header=not no_header
    )
