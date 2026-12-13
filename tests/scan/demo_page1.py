"""Page 1 of six demo papers as pypdf 7.2 reads it. No PDF is kept in the repo.

Copied from the PDFs `demo install` fetches from arXiv: `segments` are the pieces of
text with their effective size and height (what `scan._segments` gives, rotated
pieces such as the arXiv margin stamp left out), and `text` is the page text
(`page.extract_text()`). Both are cut after the abstract heading, and long author
and affiliation lists are shortened. `title` is the title arXiv records.

Five titles are set in small capitals (ICLR style): each capital at full size, the
rest as smaller capitals. The scanner's largest-font title kept only the full-size
pieces, and the folder names came out as learning-l-g-r, efficient-ra-f,
small-i-m-e-ra-t and improving-recomp-i-a-lm. The sixth is an ordinary title.
"""
HEIGHT = 792.0

SELF_RAG = {
    "file": "2310.11511v1.pdf",
    "title": "Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection",
    "segments": [
        (9.96, 756.6, "Preprint."),
        (17.22, 698.4, "S"), (13.77, 698.4, "ELF"), (17.22, 698.4, "-"), (13.77, 698.4, "RAG"),
        (17.22, 698.4, ": L"), (13.77, 698.4, "EARNING TO"), (17.22, 698.4, "R"), (13.77, 698.4, "ETRIEVE"),
        (17.22, 698.4, ", G"), (13.77, 698.4, "ENERATE"), (17.22, 698.4, ","), (13.77, 698.4, "AND"),
        (17.22, 678.5, "C"), (13.77, 678.5, "RITIQUE THROUGH"), (17.22, 678.5, "S"), (13.77, 678.5, "ELF"),
        (17.22, 678.5, "-R"), (13.77, 678.5, "EFLECTION"),
        (9.96, 645.2, "Akari Asai"), (6.97, 648.8, "†"), (9.96, 645.2, ", Zeqiu Wu"), (6.97, 648.8, "†"),
        (9.96, 645.2, ", Yizhong Wang"), (6.97, 648.8, "†§"),
        (6.97, 637.1, "†"), (9.96, 633.5, "University of Washington"),
        (11.96, 581.3, "A"), (9.56, 581.3, "BSTRACT"),
    ],
    "text": "Preprint.\n"
            "SELF-RAG: LEARNING TO RETRIEVE, GENERATE, AND\n"
            "CRITIQUE THROUGH SELF-REFLECTION\n"
            "Akari Asai†, Zeqiu Wu†, Yizhong Wang†§\n"
            "†University of Washington\n"
            "ABSTRACT",
}

RANDLORA = {
    "file": "2502.00987v2.pdf",
    "title": "RandLoRA: Full-rank parameter-efficient fine-tuning of large models",
    "segments": [
        (9.96, 756.6, "Published as a conference paper at ICLR 2025"),
        (17.22, 698.4, "R"), (13.77, 698.4, "AND"), (17.22, 698.4, "L"), (13.77, 698.4, "O"),
        (17.22, 698.4, "RA: F"), (13.77, 698.4, "ULL"), (17.22, 698.4, "-"), (13.77, 698.4, "RANK PARAMETER"),
        (17.22, 698.4, "-"), (13.77, 698.4, "EFFICIENT"),
        (13.77, 678.5, "FINE"), (17.22, 678.5, "-"), (13.77, 678.5, "TUNING OF LARGE MODELS"),
        (9.96, 647.4, "Paul Albert Frederic Z. Zhang Hemanth Saratchandran"),
        (9.96, 620.5, "Australian Institute for Machine Learning The University of Adelaide"),
        (11.96, 554.4, "A"), (9.56, 554.4, "BSTRACT"),
    ],
    "text": "Published as a conference paper at ICLR 2025\n"
            "RANDLORA: FULL-RANK PARAMETER-EFFICIENT\n"
            "FINE-TUNING OF LARGE MODELS\n"
            "Paul Albert Frederic Z. Zhang Hemanth Saratchandran\n"
            "Australian Institute for Machine Learning The University of Adelaide\n"
            "ABSTRACT",
}

TRAIN_SMALL = {
    "file": "2502.13533v2.pdf",
    "title": "Train Small, Infer Large: Memory-Efficient LoRA Training for Large Language Models",
    "segments": [
        (9.96, 756.6, "Published as a conference paper at ICLR 2025"),
        (17.22, 697.8, "T"), (13.77, 697.8, "RAIN"), (17.22, 697.8, "S"), (13.77, 697.8, "MALL"),
        (17.22, 697.8, ", I"), (13.77, 697.8, "NFER"), (17.22, 697.8, "L"), (13.77, 697.8, "ARGE"),
        (17.22, 697.8, ": M"), (13.77, 697.8, "EMORY"), (17.22, 697.8, "-E"), (13.77, 697.8, "FFICIENT"),
        (17.22, 677.8, "L"), (13.77, 677.8, "O"), (17.22, 677.8, "RA T"), (13.77, 677.8, "RAINING FOR"),
        (17.22, 677.8, "L"), (13.77, 677.8, "ARGE"), (17.22, 677.8, "L"), (13.77, 677.8, "ANGUAGE"),
        (17.22, 677.8, "M"), (13.77, 677.8, "ODELS"),
        (9.96, 646.7, "Jun Zhang"), (6.97, 650.3, "1"), (6.97, 650.3, ","), (6.97, 650.3, "3"),
        (6.97, 650.3, "∗"), (9.96, 646.7, ", Jue Wang"), (6.97, 650.3, "1"), (6.97, 650.3, ","),
        (6.97, 650.3, "3"),
        (6.97, 627.5, "1"),
        (9.96, 623.9, "The State Key Laboratory of Blockchain and Data Security, Zhejiang University"),
        (11.96, 515.2, "A"), (9.56, 515.2, "BSTRACT"),
    ],
    "text": "Published as a conference paper at ICLR 2025\n"
            "TRAIN SMALL, INFER LARGE: MEMORY-EFFICIENT\n"
            "LORA TRAINING FOR LARGE LANGUAGE MODELS\n"
            "Jun Zhang1,3∗, Jue Wang1,3\n"
            "1The State Key Laboratory of Blockchain and Data Security, Zhejiang University\n"
            "ABSTRACT",
}

RECOMP = {
    "file": "2310.04408v1.pdf",
    "title": "RECOMP: Improving Retrieval-Augmented LMs with Compression and Selective Augmentation",
    "segments": [
        (17.22, 698.4, "RECOMP: I"), (13.77, 698.4, "MPROVING"), (17.22, 698.4, "R"), (13.77, 698.4, "ETRIEVAL"),
        (17.22, 698.4, "-A"), (13.77, 698.4, "UGMENTED"), (17.22, 698.4, "LM"), (13.77, 698.4, "S"),
        (13.77, 678.5, "WITH"), (17.22, 678.5, "C"), (13.77, 678.5, "OMPRESSION AND"), (17.22, 678.5, "S"),
        (13.77, 678.5, "ELECTIVE"), (17.22, 678.5, "A"), (13.77, 678.5, "UGMENTATION"),
        (9.96, 647.4, "Fangyuan Xu"), (6.97, 651.0, "1"), (9.96, 647.4, ", Weijia Shi"), (6.97, 651.0, "2"),
        (9.96, 647.4, ", Eunsol Choi"), (6.97, 651.0, "1"),
        (9.96, 636.5, "Department of Computer Science"),
        (11.96, 561.5, "A"), (9.56, 561.5, "BSTRACT"),
    ],
    "text": "RECOMP: IMPROVING RETRIEVAL-AUGMENTED LMS\n"
            "WITH COMPRESSION AND SELECTIVE AUGMENTATION\n"
            "Fangyuan Xu1, Weijia Shi2, Eunsol Choi1\n"
            "Department of Computer Science\n"
            "ABSTRACT",
}

# Set with the arXiv LaTeX template, whose PDF metadata title is the template's own:
# "A template for the arxiv style". That boilerplate once named the folder
# siriwardhana-a-template-for-the-arxiv.
RAG_END2END = {
    "file": "2106.11517v1.pdf",
    "title": "Fine-tune the Entire RAG Architecture (including DPR retriever) for Question-Answering",
    "meta_title": "A template for the arxiv style",
    "segments": [
        (17.22, 681.2, "F"), (13.77, 681.2, "INE"), (17.22, 681.2, "-"), (13.77, 681.2, "TUNE THE"),
        (17.22, 681.2, "E"), (13.77, 681.2, "NTIRE"), (17.22, 681.2, "RAG A"), (13.77, 681.2, "RCHITECTURE"),
        (17.22, 681.2, "("), (13.77, 681.2, "INCLUDING"),
        (17.22, 661.3, "DPR"), (13.77, 661.3, "RETRIEVER"), (17.22, 661.3, ")"), (13.77, 661.3, "FOR"),
        (17.22, 661.3, "Q"), (13.77, 661.3, "UESTION"), (17.22, 661.3, "-A"), (13.77, 661.3, "NSWERING"),
        (9.96, 622.3, "A P"), (7.97, 622.3, "REPRINT"),
        (9.96, 590.0, "Shamane Siriwardhana"), (9.96, 579.1, "Auckland Bioengineering Instutute"),
        (9.96, 590.0, "Rivindu Weerasekera"), (9.96, 579.1, "The University of Auckland"),
        (9.96, 434.8, "June 23, 2021"),
        (11.96, 408.0, "A"), (9.56, 408.0, "BSTRACT"),
    ],
    "text": "arXiv:2106.11517v1  [cs.IR]  22 Jun 2021\n"
            "FINE-TUNE THE ENTIRE RAG ARCHITECTURE (INCLUDING\n"
            "DPR RETRIEVER) FOR QUESTION-ANSWERING\n"
            "A PREPRINT\n"
            "Shamane Siriwardhana\n"
            "Auckland Bioengineering Instutute\n"
            "Rivindu Weerasekera\n"
            "The University of Auckland\n"
            "June 23, 2021\n"
            "ABSTRACT",
}

# Only the system's name is in small capitals; the rest of the title is full size.
REFCHECKER = {
    "file": "2405.14486v1.pdf",
    "height": 841.89,
    "title": "RefChecker: Reference-based Fine-grained Hallucination Checker and Benchmark for Large Language Models",
    "segments": [
        (14.35, 758.5, "R"), (11.48, 758.5, "EF"), (14.35, 758.5, "C"), (11.48, 758.5, "HECKER"),
        (14.35, 758.5, ": Reference-based Fine-grained Hallucination Checker and"),
        (14.35, 742.6, "Benchmark for Large Language Models"),
        (11.96, 719.8, "Xiangkun Hu"), (7.97, 724.1, "1"), (11.96, 719.8, ", Dongyu Ru"), (7.97, 724.1, "1"),
        (11.96, 618.3, "Abstract"),
    ],
    "text": "REFCHECKER: Reference-based Fine-grained Hallucination Checker and\n"
            "Benchmark for Large Language Models\n"
            "Xiangkun Hu1, Dongyu Ru1\n"
            "Abstract",
}

# An ordinary title: one size, upper and lower case. Nothing to repair.
LLM_ADAPTERS = {
    "file": "2304.01933v3.pdf",
    "height": 841.89,
    "title": "LLM-Adapters: An Adapter Family for Parameter-Efficient Fine-Tuning of Large Language Models",
    "segments": [
        (14.35, 761.1, "LLM-Adapters: An Adapter Family for Parameter-Efficient Fine-Tuning of"),
        (14.35, 745.2, "Large Language Models"),
        (11.96, 724.4, "Zhiqiang Hu"), (7.97, 728.8, "1"), (11.96, 724.4, "Lei Wang"), (7.97, 728.8, "2"),
        (7.97, 728.8, "∗"),
        (7.97, 700.9, "1"), (11.96, 696.6, "Singapore University of Technology and Design"),
        (11.96, 618.3, "Abstract"),
    ],
    "text": "LLM-Adapters: An Adapter Family for Parameter-Efficient Fine-Tuning of\n"
            "Large Language Models\n"
            "Zhiqiang Hu1 Lei Wang2 ∗\n"
            "1Singapore University of Technology and Design\n"
            "Abstract",
}

SMALL_CAPS = [SELF_RAG, RANDLORA, TRAIN_SMALL, RECOMP, RAG_END2END, REFCHECKER]


def segments(page: dict) -> list[tuple[float, float, str, bool]]:
    """The fixture's pieces in the shape `scan._segments` gives them: (size, y, text, rotated)."""
    return [(size, y, text, False) for size, y, text in page["segments"]]


def height(page: dict) -> float:
    return page.get("height", HEIGHT)
