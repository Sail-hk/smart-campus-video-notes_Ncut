"""文本清洗模块

对 ASR 转写的原始文字进行清洗：
- 去除口语化表达和语气词
- 合并重复内容
- 修正标点符号
- 去除无意义的停顿词
"""

import re


# 常见口语化语气词和填充词
FILLER_WORDS = [
    "嗯", "啊", "呃", "额", "哎", "唉", "哦", "噢",
    "那个", "这个", "就是说", "然后呢", "对吧", "是不是",
    "怎么说呢", "我觉得吧", "反正就是", "基本上",
]


def clean_transcript(text: str) -> str:
    """清洗转写文本

    Args:
        text: 原始转写文本

    Returns:
        清洗后的文本
    """
    if not text:
        return ""

    # 1. 去除多余空白
    text = re.sub(r'\s+', ' ', text).strip()

    # 2. 去除句首句尾的语气词
    for word in FILLER_WORDS:
        # 句首
        text = re.sub(rf'(?<=[\n。！？.!?]){re.escape(word)}[，,]?\s*', '', text)
        # 独立出现
        text = re.sub(rf'\b{re.escape(word)}\b[，,]?\s*', '', text)

    # 3. 修正标点符号
    text = _fix_punctuation(text)

    # 4. 合并连续重复的句子
    text = _deduplicate_sentences(text)

    # 5. 去除过短的碎片（可能是噪音）
    text = _remove_short_fragments(text)

    # 6. 最终清理
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'[，,]{2,}', '，', text)
    text = re.sub(r'[。.]{2,}', '。', text)

    return text


def _fix_punctuation(text: str) -> str:
    """修正标点符号"""
    # 统一中英文标点
    replacements = {
        ',': '，',
        '.': '。',
        '!': '！',
        '?': '？',
        ':': '：',
        ';': '；',
        '(': '（',
        ')': '）',
    }
    # 只替换在中文上下文中的英文标点
    for en, zh in replacements.items():
        # 中文字符后面的英文标点
        text = re.sub(rf'([一-鿿]){re.escape(en)}', rf'\1{zh}', text)
        # 英文标点后面的中文字符
        text = re.sub(rf'{re.escape(en)}([一-鿿])', rf'{zh}\1', text)

    return text


def _deduplicate_sentences(text: str) -> str:
    """去除连续重复的句子"""
    # 按句号、问号、感叹号分句
    sentences = re.split(r'([。！？.!?])', text)

    result = []
    prev = ""
    for i in range(0, len(sentences) - 1, 2):
        sent = sentences[i].strip()
        punct = sentences[i + 1] if i + 1 < len(sentences) else ""

        if sent and sent != prev:
            result.append(sent + punct)
        prev = sent

    # 处理最后一个没有标点的句子
    if len(sentences) % 2 == 1 and sentences[-1].strip():
        result.append(sentences[-1].strip())

    return "".join(result)


def _remove_short_fragments(text: str, min_length: int = 3) -> str:
    """移除过短的碎片"""
    # 按句分割
    sentences = re.split(r'(?<=[。！？.!?])', text)
    # 保留足够长的句子
    cleaned = [s.strip() for s in sentences if len(s.strip()) >= min_length]
    return "".join(cleaned)
