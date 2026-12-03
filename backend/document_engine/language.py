from langdetect import DetectorFactory, detect
from langdetect.lang_detect_exception import LangDetectException

DetectorFactory.seed = 0  # deterministic


def detect_language(text: str) -> str | None:
    sample = text.strip()[:5000]
    if len(sample) < 20:
        return None
    try:
        return detect(sample)
    except LangDetectException:
        return None
