import logging

from .convert import convert_text_file_to_conllu, convert_conllu_file_to_text
from .output_cleaner import clean_file


def parse_args():
    from argparse import ArgumentParser
    main_parser = ArgumentParser(prog="text2text_coref",
                                 description="Coreference resolution plaintext convertor",)
    subparsers = main_parser.add_subparsers(required=True, dest='action')
    parser = subparsers.add_parser(
        "clean",
        prog="output_cleaner",
        help="LLM Output Cleaner for Coreference Resolution",
    )

    # parser.add_argument("command", type=Command, choices=list(Command))
    parser.add_argument("filename")
    parser.add_argument("gold_filename")
    parser.add_argument("-o", "--output_filename", default=None)
    parser.add_argument(
        "-z",
        "--zero_mentions",
        action="store_true",
        help="Map zero mentions in the output to the gold empty nodes in CoNLLu.",
    )
    parser.add_argument(
        "-F",
        "--format",
        choices=["txt", "eml"],
        default="txt",
        help="Format of the input and output documents. 'txt' for plain text with inline annotations, 'eml' for EML format.",
    )

    conllu2text_parser = subparsers.add_parser(
        "conllu2text",
        prog="conllu2text_convertor",
        help="converts conllu with coference annotations into linear text format"
    )

    conllu2text_parser.add_argument("filename")
    conllu2text_parser.add_argument("-o", "--output_filename", default=None)
    conllu2text_parser.add_argument(
        "-z",
        "--zero_mentions",
        action="store_true",
        help="Include zero mentions in output text.",
    )

    conllu2text_parser.add_argument(
        "-b",
        "--blind",
        action="store_true",
        help="discard annotations",
    )

    conllu2text_parser.add_argument(
        "-s",
        "--sequential_ids",
        action="store_true",
        help="Renumber entity ids starting from 1",
    )

    conllu2text_parser.add_argument(
        "-f",
        "--no_empty_node_form",
        action="store_true",
        help="Do not include empty node forms in the output text.",
    )

    text2conllu_parser = subparsers.add_parser(
        "text2conllu",
        prog="text2conll_convertor",
        help="converts text with coreference annotations into standard CoNLLu format"
    )

    text2conllu_parser.add_argument("filename")
    text2conllu_parser.add_argument("skeleton_filename")
    text2conllu_parser.add_argument("-o", "--output_filename", default=None)
    text2conllu_parser.add_argument(
        "-z",
        "--zero_mentions",
        action="store_true",
        help="Map zero mentions in the output to the gold empty nodes in CoNLLu.",
    )

    conllu2json_parser = subparsers.add_parser(
        "conllu2json",
        prog="conllu2json_convertor",
        help="converts conllu with coference annotations into clustered json format"
    )

    conllu2json_parser.add_argument("filename")
    conllu2json_parser.add_argument("-o", "--output_filename", default=None)
    conllu2json_parser.add_argument(
        "-s",
        "--sequential_ids",
        action="store_true",
        help="Renumber entity ids starting from 1",
    )
    conllu2json_parser.add_argument(
        "-z",
        "--zero_mentions",
        action="store_true",
        help="Include zero mentions in output text.",
    )

    conllu2json_parser.add_argument(
        "-b",
        "--blind",
        action="store_true",
        help="discard annotations",
    )

    conllu2json_parser.add_argument(
        "-f",
        "--no_empty_node_form",
        action="store_true",
        help="Do not include empty node forms in the output text.",
    )

    json2conllu_parser = subparsers.add_parser(
        "json2conllu",
        prog="json2conllu_convertor",
        help="converts clustered json format into conllu with coference annotations"
    )
    json2conllu_parser.add_argument("json_filename")
    json2conllu_parser.add_argument("conllu_skeleton_filename")
    json2conllu_parser.add_argument("-o", "--output_filename", default=None)
    json2conllu_parser.add_argument(
        "-g",
        "--use_gold_empty_nodes",
        action="store_true",
        help="Use gold empty nodes from the skeleton CoNLLu file.",
    )

    conllu2eml_parser = subparsers.add_parser(
        "conllu2eml",
        prog="conllu2eml_convertor",
        help="converts conllu with coference annotations into eml format"
    )
    conllu2eml_parser.add_argument("filename")
    conllu2eml_parser.add_argument("-o", "--output_filename", default=None)
    conllu2eml_parser.add_argument(
        "-s",
        "--sequential_ids",
        action="store_true",
        help="Renumber entity ids starting from 1",
    )
    conllu2eml_parser.add_argument(
        "-z",
        "--zero_mentions",
        action="store_true",
        help="Include zero mentions in output eml.",
    )
    conllu2eml_parser.add_argument(
        "-b",
        "--blind",
        action="store_true",
        help="discard annotations",
    )
    conllu2eml_parser.add_argument(
        "-f",
        "--no_empty_node_form",
        action="store_true",
        help="Do not include empty node forms in the output eml.",
    )
    eml2conllu_parser = subparsers.add_parser(
        "eml2conllu",
        prog="eml2conllu_convertor",
        help="converts eml format with coference annotations into conllu format"
    )
    eml2conllu_parser.add_argument("filename")
    eml2conllu_parser.add_argument("skeleton_filename")
    eml2conllu_parser.add_argument("-o", "--output_filename", default=None)

    conllu2cxml_parser = subparsers.add_parser(
        "conllu2cxml",
        prog="conllu2cxml_convertor",
        help="converts conllu with coference annotations into cxml format"
    )
    conllu2cxml_parser.add_argument("filename")
    conllu2cxml_parser.add_argument("-o", "--output_filename", default=None)
    conllu2cxml_parser.add_argument(
        "-e",
        "--no_empty_nodes",
        action="store_true",
        help="Do not include empty nodes (zero mentions) in output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-O",
        "--original_ids",
        action="store_true",
        help="Keep original entity ids in each document.",
    )
    conllu2cxml_parser.add_argument(
        "-b",
        "--blind",
        action="store_true",
        help="Discard mention annotations.",
    )
    conllu2cxml_parser.add_argument(
        "-f",
        "--no_empty_node_form",
        action="store_true",
        help="Do not include empty node forms in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-D",
        "--no_documents",
        action="store_true",
        help="Do not include document marks in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-S",
        "--no_sentence_boundaries",
        action="store_true",
        help="Do not include sentence boundaries in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-r",
        "--reduce_discontinuous",
        action="store_true",
        help="Reduce discontinuous mentions in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-E",
        "--no_entity_ids",
        action="store_true",
        help="Do not include entity IDs in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-i",
        "--sentence_ids",
        action="store_true",
        help="Include sentence IDs in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-I",
        "--doc_ids",
        action="store_true",
        help="Include document IDs in the output cxml.",
    )
    # conllu2cxml_parser.add_argument(
    #     "-a",
    #     "--writdataset_id",
    #     action="store_true",
    #     help="Include dataset ID in the output cxml.",
    # )
    conllu2cxml_parser.add_argument(
        "-H",
        "--no_header",
        action="store_true",
        help="Do not include XML header in the output cxml.",
    )
    conllu2cxml_parser.add_argument(
        "-d",
        "--dataset_id",
        nargs="?",
        default=False,
        const=True,
        type=str,
        help="Specify the dataset ID for the output cxml.",
    )

    cxml2conllu_parser = subparsers.add_parser(
        "cxml2conllu",
        prog="cxml2conllu_convertor",
        help="converts cxml coreference annotations into conllu format"
    )
    cxml2conllu_parser.add_argument("filename")
    cxml2conllu_parser.add_argument("skeleton_filename")
    cxml2conllu_parser.add_argument("-o", "--output_filename", default=None)

    repair_cxml_parser = subparsers.add_parser(
        "repair-cxml",
        aliases=["repair_cxml"],
        prog="cxml_repair",
        help="repairs malformed CXML output",
    )
    repair_cxml_parser.add_argument("filename")
    repair_cxml_parser.add_argument("-o", "--output_filename", default=None)


    return main_parser.parse_args()


def main():
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        datefmt="%m/%d/%Y %H:%M:%S",
    )
    if args.action == "clean":
        del args.action
        clean_file(**vars(args))
    elif args.action == "text2conllu":
        del args.action
        convert_text_file_to_conllu(**vars(args))
    elif args.action == "conllu2text":
        del args.action
        convert_conllu_file_to_text(**vars(args))
    elif args.action == "conllu2json":
        from .json_format import convert_conllu_file_to_json
        del args.action
        convert_conllu_file_to_json(**vars(args))
    elif args.action == "json2conllu":
        from .json_format import convert_json_to_conllu
        del args.action
        convert_json_to_conllu(**vars(args))
    elif args.action == "conllu2eml":
        from .eml_format import convert_conllu_file_to_eml
        del args.action
        convert_conllu_file_to_eml(**vars(args))
    elif args.action == "eml2conllu":
        from .eml_format import convert_eml_file_to_conllu
        del args.action
        convert_eml_file_to_conllu(**vars(args))
    elif args.action == "conllu2cxml":
        from .cxml_format import convert_conllu_file_to_cxml
        del args.action
        convert_conllu_file_to_cxml(**vars(args))
    elif args.action == "cxml2conllu":
        from .cxml_format import convert_cxml_file_to_conllu
        del args.action
        convert_cxml_file_to_conllu(**vars(args))
    elif args.action in ("repair-cxml", "repair_cxml"):
        from .cxml_repair import repair_cxml_file
        del args.action
        repair_cxml_file(**vars(args))



if __name__ == "__main__":
    main()
