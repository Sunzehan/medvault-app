"""Bilingual medical query expansion for the English demo index.

The shipped vector index uses an English embedding model and an English BM25
tokenizer, while MedVault accepts Chinese questions.  Dense retrieval can still
find a named patient's chunks because the pool is restricted to that patient,
but scope-wide retrieval and cohort questions need English query terms to hit
the right records.  This module is a small, transparent clinical glossary used
only as a *retrieval expansion*: it never changes the user's original question,
the authorized scope, the prompt question, or the cited evidence.

Keep the glossary in ordinary clinical vocabulary (conditions, drug classes,
common labs, chart fields).  Longer Chinese terms are matched first so
"心房颤动" is not shadowed by a shorter overlapping key.
"""
import re

_CJK_RX = re.compile(r"[\u4e00-\u9fff]")

# Chinese term -> English retrieval terms.  Terms are appended to the query
# only; an English question is left untouched.
_MEDICAL_GLOSSARY = {
    # diagnoses / conditions in the demo corpus and common synonyms
    "乳腺癌": "stage II breast carcinoma breast carcinoma breast cancer",
    "结肠腺癌": "stage III colon adenocarcinoma colon adenocarcinoma colon cancer",
    "结肠癌": "stage III colon adenocarcinoma colon adenocarcinoma colon cancer",
    "甲状腺乳头状癌": "papillary thyroid carcinoma thyroid cancer",
    "甲状腺癌": "papillary thyroid carcinoma thyroid cancer",
    "多发性硬化": "multiple sclerosis",
    "帕金森病": "parkinson disease",
    "帕金森": "parkinson disease",
    "类风湿关节炎": "rheumatoid arthritis",
    "溃疡性结肠炎": "ulcerative colitis",
    "克罗恩病": "crohn disease",
    "糖尿病肾病": "type 2 diabetes with nephropathy diabetes nephropathy",
    "2型糖尿病": "type 2 diabetes with nephropathy type 2 diabetes",
    "二型糖尿病": "type 2 diabetes with nephropathy type 2 diabetes",
    "糖尿病": "type 2 diabetes with nephropathy diabetes type 2 diabetes",
    "高血压": "hypertension",
    "房颤": "atrial fibrillation",
    "心房颤动": "atrial fibrillation",
    "慢阻肺": "COPD GOLD stage 2 COPD",
    "慢性阻塞性肺疾病": "COPD GOLD stage 2 COPD",
    "慢性肾病": "chronic kidney disease stage 3 chronic kidney disease",
    "慢性肾脏病": "chronic kidney disease stage 3 chronic kidney disease",
    "丙肝肝硬化": "hepatitis C cirrhosis",
    "丙型肝炎肝硬化": "hepatitis C cirrhosis",
    "丙肝": "hepatitis C",
    "丙型肝炎": "hepatitis C",
    "肝硬化": "cirrhosis",
    "哮喘": "asthma",
    "肺炎": "pneumonia",
    "冠心病": "coronary artery disease",
    "心衰": "heart failure",
    "心力衰竭": "heart failure",
    "甲减": "hypothyroidism",
    "甲状腺功能减退": "hypothyroidism",
    "贫血": "anemia",
    "脑卒中": "stroke",
    "中风": "stroke",
    "癫痫": "epilepsy",
    "偏头痛": "migraine",
    "骨质疏松": "osteoporosis",
    "痛风": "gout",
    "抑郁": "depression",
    "焦虑": "anxiety",
    "脓毒症": "sepsis",
    "肺栓塞": "pulmonary embolism",
    "深静脉血栓": "deep vein thrombosis",
    "胃食管反流": "GERD",
    "心肌梗死": "myocardial infarction",
    "心梗": "myocardial infarction",
    "急性肾损伤": "acute kidney injury",
    # drugs / classes in the demo corpus and common examples
    "恩格列净": "empagliflozin",
    "卡培他滨": "capecitabine",
    "来曲唑": "letrozole",
    "左甲状腺素": "levothyroxine",
    "美沙拉秦": "mesalamine",
    "美沙拉嗪": "mesalamine",
    "司维拉姆": "sevelamer",
    "索磷布韦": "sofosbuvir",
    "噻托溴铵": "tiotropium",
    "托法替布": "tofacitinib",
    "阿哌沙班": "apixaban",
    "阿司匹林": "aspirin",
    "氯吡格雷": "clopidogrel",
    "华法林": "warfarin",
    "利伐沙班": "rivaroxaban",
    "达比加群": "dabigatran",
    "低分子肝素": "enoxaparin",
    "肝素": "heparin",
    "二甲双胍": "metformin",
    "胰岛素": "insulin",
    "阿托伐他汀": "atorvastatin",
    "瑞舒伐他汀": "rosuvastatin",
    "他汀": "statin",
    "青霉素": "penicillin",
    "阿莫西林": "amoxicillin",
    "头孢": "cephalosporin",
    "万古霉素": "vancomycin",
    "左氧氟沙星": "levofloxacin",
    "阿奇霉素": "azithromycin",
    "布洛芬": "ibuprofen",
    "对乙酰氨基酚": "acetaminophen",
    "泼尼松": "prednisone",
    "甲氨蝶呤": "methotrexate",
    "羟氯喹": "hydroxychloroquine",
    "来氟米特": "leflunomide",
    "甲巯咪唑": "methimazole",
    "左旋多巴": "levodopa",
    "沙丁胺醇": "albuterol",
    "布地奈德": "budesonide",
    "呋塞米": "furosemide",
    "螺内酯": "spironolactone",
    "氨氯地平": "amlodipine",
    "缬沙坦": "valsartan",
    "赖诺普利": "lisinopril",
    "美托洛尔": "metoprolol",
    "奥美拉唑": "omeprazole",
    "泮托拉唑": "pantoprazole",
    "抗凝药": "anticoagulant apixaban rivaroxaban warfarin",
    "抗凝": "anticoagulant apixaban warfarin",
    "抗血小板": "antiplatelet aspirin clopidogrel",
    "降糖药": "antidiabetic metformin empagliflozin",
    "降压药": "antihypertensive",
    "免疫抑制剂": "immunosuppressant tofacitinib methotrexate",
    "化疗": "chemotherapy capecitabine",
    "靶向药": "targeted therapy letrozole",
    "利尿剂": "diuretic furosemide",
    "抗生素": "antibiotic",
    # labs / chart fields
    "糖化血红蛋白": "HbA1c hemoglobin a1c",
    "血红素a1c": "HbA1c hemoglobin a1c",
    "血糖": "glucose",
    "肌酐": "creatinine",
    "谷丙转氨酶": "ALT",
    "丙氨酸氨基转移酶": "ALT",
    "谷草转氨酶": "AST",
    "天冬氨酸氨基转移酶": "AST",
    "促甲状腺激素": "TSH",
    "血红蛋白": "hemoglobin",
    "血小板": "platelets",
    "白细胞": "WBC",
    "血钾": "potassium",
    "血钠": "sodium",
    "胆红素": "bilirubin",
    "白蛋白": "albumin",
    "肌钙蛋白": "troponin",
    "乳酸": "lactate",
    "估算肾小球滤过率": "eGFR",
    "化验": "lab summary",
    "实验室检查": "lab summary",
    "检验结果": "lab summary",
    "肝功能": "ALT AST",
    "肾功能": "creatinine eGFR",
    "诊断": "diagnosis",
    "用药": "medication treatment plan",
    "药物": "medication drug",
    "处方": "medication prescription",
    "剂量": "dose",
    "病灶": "lesion mass tumor nodule",
    "肿瘤": "tumor lesion",
    "肿块": "mass lesion",
    "结节": "nodule lesion",
    "病变": "lesion",
    "大小": "size diameter",
    "直径": "diameter size",
    "左侧": "left",
    "右侧": "right",
    "双侧": "bilateral",
    "就诊日期": "visit date",
    "随访日期": "visit date follow-up",
    "时间线": "timeline visit date",
    "治疗方案": "treatment plan",
    "治疗": "treatment plan",
    "过敏史": "allergy allergic",
    "过敏": "allergy allergic",
    "影像": "imaging radiology",
    "随访": "follow-up",
}

_TERMS = sorted(_MEDICAL_GLOSSARY.items(), key=lambda kv: -len(kv[0]))


def has_cjk(text):
    return bool(_CJK_RX.search(text or ""))


def expand_query(text):
    """Return appended English retrieval terms for a Chinese query.

    English queries return an empty string.  The original text is never
    rewritten, so patient ids, negations, and scope tokens stay intact.
    """
    q = text or ""
    if not has_cjk(q):
        return ""
    found, seen = [], set()
    for zh, en in _TERMS:
        if zh in q:
            for term in en.split():
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    found.append(term)
    return " ".join(found)


def expanded_query(text):
    """Original question plus appended English terms (or the original alone)."""
    extra = expand_query(text)
    return (text or "") + ((" " + extra) if extra else "")