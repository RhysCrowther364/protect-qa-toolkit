"""
Language-pair regression tests for Pass 1 (numeric, alphanumeric, num_symbol, CJK checklist rules).
Each case is (label, source_lang, target_lang, source, target, expect_issue).
"""
import pytest

from backend.models import JobType, Segment
from backend import qa_engine

CATS = ["basic", "numeric", "alphanum", "num_symbol", "symbol", "checklist"]

CASES = [
    # European <-> European
    ("EN>DE decimal 0.250 vs 0,250", "en-GB", "de-DE", "Thickness 0.250 mm.", "Dicke 0,250 mm.", False),
    ("EN>DE decimal 1.5 vs 1,5", "en-GB", "de-DE", "Add 1.5 g.", "1,5 g zugeben.", False),
    ("EN>DE thousands 1,500 vs 1.500", "en-GB", "de-DE", "1,500 rpm.", "1.500 U/min.", False),
    ("EN>DE wrong value 1.5 vs 15", "en-GB", "de-DE", "Add 1.5 g.", "15 g zugeben.", True),
    ("EN>DE-CH Swiss 1'000.5", "en-GB", "de-CH", "1,000.5 kg.", "1'000.5 kg.", False),
    ("EN>ES-MX decimal point 0.25", "en-GB", "es-MX", "Add 0.25 g.", "Agregar 0.25 g.", False),
    ("EN>ES-MX thousands 1,250", "en-GB", "es-MX", "1,250 rpm.", "1,250 rpm.", False),
    # European -> CJK
    ("EN>ZH 1.5% vs full-width", "en-GB", "zh-CN", "1.5% water.", "１．５％的水。", False),
    ("EN>ZH 1,500 mg", "en-GB", "zh-CN", "Add 1,500 mg.", "加入1,500毫克。", False),
    ("EN>ZH 1,500 vs 1.500 mismatch", "en-GB", "zh-CN", "Add 1,500 mg.", "加入1.500毫克。", True),
    ("EN>ZH number glued to CJK", "en-GB", "zh-CN", "Contains 100.5 mg.", "含有100.5毫克。", False),
    ("EN>ZH wrong value 100.5 vs 10.5", "en-GB", "zh-CN", "Contains 100.5 mg.", "含有10.5毫克。", True),
    ("EN>ZH small number spelled", "en-GB", "zh-CN", "The device has 3 layers.", "该装置具有三层。", False),
    ("EN>ZH ordinal 1st vs 第一", "en-GB", "zh-CN", "The 1st layer.", "第一层。", False),
    ("EN>ZH ref numeral 10a", "en-GB", "zh-CN", "The arm 10a moves.", "臂10a移动。", False),
    ("EN>ZH ref numeral missing 10a", "en-GB", "zh-CN", "The arm 10a moves.", "臂10移动。", True),
    ("EN>JA ref numeral full-width", "en-GB", "ja-JP", "The arm 10a moves.", "アーム１０ａが移動する。", False),
    ("EN>KO decimal", "en-GB", "ko-KR", "Add 1.5 g.", "1.5 g를 첨가한다.", False),
    ("DE>ZH decimal 1,5 vs 1.5", "de-DE", "zh-CN", "1,5 g zugeben.", "加入1.5克。", False),
    ("DE>ZH thousands 1.500 vs 1,500", "de-DE", "zh-CN", "1.500 U/min.", "1,500转/分钟。", False),
    # CJK -> European
    ("ZH>EN full-width source", "zh-CN", "en-GB", "含有１００.５毫克。", "Contains 100.5 mg.", False),
    ("ZH>DE 1.5 vs 1,5", "zh-CN", "de-DE", "加入1.5克。", "1,5 g zugeben.", False),
    # CJK checklist rules
    ("EN>ZH ASCII ';' at end", "en-GB", "zh-CN", "a first layer;", "第一层;", True),
    ("EN>JA ASCII ',' at end", "en-GB", "ja-JP", "a first layer,", "第1層,", True),
    ("EN>ZH and-conjunction missing", "en-GB", "zh-CN", "a first layer; and", "第一层；", True),
    ("EN>ZH and-conjunction present", "en-GB", "zh-CN", "a first layer; and", "第一层；以及", False),
    ("ZH>EN full-width '。' left in target", "zh-CN", "en-GB", "第一层。", "The first layer。", True),
    # Unit spacing is fine; chemical locants / stereodescriptors must stay joined
    ("EN>ES 400MHz vs 400 MHz", "en-GB", "es-MX", "a Bruker 400MHz spectrometer.", "un espectrómetro Bruker 400 MHz.", False),
    ("EN>ES 30V vs 30 V", "en-GB", "es-MX", "Cone voltage 30V.", "Voltaje de cono 30 V.", False),
    ("EN>ES 2M vs 2 M", "en-GB", "es-MX", "an aqueous 2M sodium hydroxide solution.", "una solución acuosa de hidróxido de sodio 2 M.", False),
    ("EN>ES (1S) split to (1 S )", "en-GB", "es-MX", "N-[(1S)-1-ethyl]amide", "N-[(1 S )-1-etil]amida", True),
    ("EN>ES 1H-pyrazole split to 1 H-pirazol", "en-GB", "es-MX", "1-methyl-1H-pyrazole", "1-metil-1 H-pirazol", True),
]


@pytest.mark.parametrize("label,src_lang,tgt_lang,source,target,expect_issue", CASES, ids=[c[0] for c in CASES])
def test_language_pair_rules(label, src_lang, tgt_lang, source, target, expect_issue):
    seg = Segment(
        file_name="f.sdlxliff", seg_id="1", source=source, target=target,
        status="Translated", source_lang=src_lang, target_lang=tgt_lang,
    )
    issues, *_ = qa_engine.run_qa_analysis(segments=[seg], categories=CATS, job_type=JobType.DCT)
    details = [f"{i.category}: {i.detail}" for i in issues]
    assert bool(issues) == expect_issue, details
