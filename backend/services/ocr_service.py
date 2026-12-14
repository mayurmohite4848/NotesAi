import os
import re
import io
import json
import base64
import urllib.request
import urllib.error
from PIL import Image, ImageOps

_EASYOCR_READER = None

# Common English shorthand dictionary for local fallback
SHORTHAND_WORDS = {
    'w/': 'with',
    'w/o': 'without',
    'w/i': 'within',
    'b/c': 'because',
    'b/w': 'between',
    'e.g.': 'for example',
    'i.e.': 'that is',
    'approx': 'approximately',
    'approx.': 'approximately',
    'vs': 'versus',
    'vs.': 'versus',
    'dept': 'department',
    'dept.': 'department',
    'asap': 'as soon as possible',
    'tbd': 'to be determined',
    'tba': 'to be announced',
    'eta': 'estimated time of arrival',
    'mgmt': 'management',
    'mgt': 'management',
    'org': 'organization',
    'corp': 'corporation',
    'info': 'information',
    'temp': 'temporary',
    'avg': 'average',
    'diff': 'difference',
    'eval': 'evaluation',
    'calc': 'calculation',
    'intro': 'introduction',
    'reqs': 'requirements',
    'req': 'requirement',
    'impl': 'implementation',
    'config': 'configuration',
    'doc': 'document',
    'docs': 'documents',
    'spec': 'specification',
    'specs': 'specifications',
    'arch': 'architecture',
    'db': 'database',
    'auth': 'authentication',
    'sync': 'synchronization',
    'async': 'asynchronous',
    'dev': 'development',
    'devs': 'developers',
    'prod': 'production',
    'env': 'environment',
    'fn': 'function',
    'func': 'function',
    'msg': 'message',
    'pkg': 'package',
    'num': 'number',
    'no.': 'number',
    'ref': 'reference',
    'stmt': 'statement',
    'sec': 'section',
    'para': 'paragraph',
    'sys': 'system',
    'ui': 'UI',
    'ux': 'UX',
    'pr': 'PR',
    'api': 'API',
    'sql': 'SQL',
    'min': 'minimum',
    'max': 'maximum'
}

COMMON_OCR_WORD_CORRECTIONS = {
    r'\brnake\b': 'make',
    r'\brnade\b': 'made',
    r'\bfrorn\b': 'from',
    r'\binforrnation\b': 'information',
    r'\bprograrn\b': 'program',
    r'\bsystern\b': 'system',
    r'\bexarnple\b': 'example',
    r'\brnodule\b': 'module',
    r'\brnodel\b': 'model',
    r'\bterrn\b': 'term',
    r'\bforrn\b': 'form',
    r'\bperforrn\b': 'perform',
    r'\brneet\b': 'meet',
    r'\brneeting\b': 'meeting',
    r'\brnethod\b': 'method',
    r'\btirn\b': 'time',
    r'\btirne\b': 'time',
    r'\bsurn\b': 'sum',
    r'\brnost\b': 'most',
    r'\bclata\b': 'data',
    r'\bclatabase\b': 'database',
    r'\bclraw\b': 'draw',
    r'\bclate\b': 'date',
    r'\bclrive\b': 'drive',
    r'\bclocument\b': 'document',
    r'\bcletail\b': 'detail',
    r'\bvvith\b': 'with',
    r'\bvvork\b': 'work',
    r'\bvvrite\b': 'write',
    r'\bvvhere\b': 'where',
    r'\bvvhich\b': 'which',
    r'\bvvhile\b': 'while'
}

def get_ocr_reader():
    """Lazy loader for the PyTorch-based EasyOCR reader."""
    global _EASYOCR_READER
    if _EASYOCR_READER is None:
        try:
            import easyocr
            _EASYOCR_READER = easyocr.Reader(['en'], gpu=False, verbose=False)
        except Exception as e:
            print(f"Warning: Could not initialize PyTorch EasyOCR: {e}")
            _EASYOCR_READER = False
    return _EASYOCR_READER if _EASYOCR_READER is not False else None

def correct_ocr_handwriting_errors(text):
    """Repairs common character confusion errors in OCR output."""
    if not text:
        return ""
    result = text
    for pattern, replacement in COMMON_OCR_WORD_CORRECTIONS.items():
        def replace_with_case(match):
            matched = match.group(0)
            if matched.isupper():
                return replacement.upper()
            elif matched[0].isupper():
                return replacement.capitalize()
            return replacement
        result = re.sub(pattern, replace_with_case, result, flags=re.IGNORECASE)

    result = re.sub(r'([a-zA-Z])0([a-zA-Z])', r'\g<1>o\g<2>', result)
    result = re.sub(r'([a-zA-Z])1([a-zA-Z])', r'\g<1>l\g<2>', result)
    result = re.sub(r'([a-zA-Z]+)\s*[\'’`]\s*([a-zA-Z]+)', r"\1'\2", result)
    result = re.sub(r'[ \t]+', ' ', result)
    return result

def expand_abbreviations_and_shortforms(text):
    """Expands common handwritten shortforms and abbreviations to full clear English."""
    if not text:
        return ""
    tokens = re.split(r'(\s+|[.,!?;:\(\)\[\]\{\}"\'])', text)
    result = []
    for token in tokens:
        token_clean = token.strip()
        token_lower = token_clean.lower()
        if token_lower in SHORTHAND_WORDS:
            expansion = SHORTHAND_WORDS[token_lower]
            if token_clean.isupper() and len(token_clean) > 2:
                expansion = expansion.upper()
            elif token_clean and token_clean[0].isupper():
                expansion = expansion.capitalize()
            result.append(expansion)
        else:
            result.append(token)
    return "".join(result)

import time
try:
    from backend.db import log_llm_telemetry
except ImportError:
    from db import log_llm_telemetry

CANDIDATE_GEMINI_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash"
]

_MAX_OCR_EDGE_PX = 2048

# In-memory circuit breaker: caches rate-limited models so subsequent pages skip them instantly
_MODEL_RATE_LIMIT_COOLDOWNS = {}


def _detect_sideways_rotation_angle(gray_img):
    """
    Detects if a landscape image is a portrait handwritten notebook page shot sideways.
    In upright ruled notebooks, horizontal lines and text rows create strong row-to-row variance.
    When rotated 90 degrees, those lines become vertical stripes (col variance >> row variance).
    Returns 270 (rotate 90 deg CW), 90 (rotate 90 deg CCW), or 0 (leave unchanged).
    """
    w, h = gray_img.size
    if min(w, h) < 400 or w <= h * 1.18:
        return 0

    sample_n = 120
    small = gray_img.resize((sample_n, sample_n))
    pixels = list(small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata())

    row_means = [sum(pixels[y * sample_n:(y + 1) * sample_n]) / sample_n for y in range(sample_n)]
    col_means = [sum(pixels[x::sample_n]) / sample_n for x in range(sample_n)]

    def _variance(vals):
        mean = sum(vals) / len(vals)
        return sum((v - mean) ** 2 for v in vals) / len(vals)

    row_var = _variance(row_means)
    col_var = _variance(col_means)

    if col_var > max(10.0, row_var * 1.4):
        strip_w = max(1, sample_n // 6)
        left_mean = sum(col_means[:strip_w]) / strip_w
        right_mean = sum(col_means[-strip_w:]) / strip_w
        if right_mean > left_mean + 6.0:
            return 90
        return 270

    return 0


def normalize_image_orientation(image_path, save_back=True):
    """
    Applies EXIF orientation transpose and corrects sideways handwritten notebook photos.
    Optionally writes the normalized upright image back to disk so stored scans and OCR match.
    """
    try:
        with Image.open(image_path) as img:
            exif_before = img.getexif().get(274, 1)
            upright = ImageOps.exif_transpose(img)
            changed = (exif_before != 1) or (upright.size != img.size)

            if exif_before == 1:
                angle = _detect_sideways_rotation_angle(upright.convert("L"))
                if angle == 270:
                    upright = upright.transpose(Image.Transpose.ROTATE_270)
                    changed = True
                elif angle == 90:
                    upright = upright.transpose(Image.Transpose.ROTATE_90)
                    changed = True

            if save_back and changed:
                if max(upright.size) > _MAX_OCR_EDGE_PX:
                    upright.thumbnail((_MAX_OCR_EDGE_PX, _MAX_OCR_EDGE_PX), Image.Resampling.LANCZOS)
                ext = os.path.splitext(image_path)[1].lower()
                if ext in (".jpg", ".jpeg"):
                    if upright.mode not in ("RGB", "L"):
                        upright = upright.convert("RGB")
                    upright.save(image_path, format="JPEG", quality=85, optimize=True)
                else:
                    upright.save(image_path)
            return changed
    except Exception as e:
        print(f"[OCR] Orientation normalization skipped for {image_path}: {e}")
        return False


def _prepare_image_bytes_for_ocr(image_path):
    """
    Loads an image as upright, size-bounded bytes ready for multi-modal Gemini Vision OCR.
    Normalizes EXIF/sideways orientation in-memory and caps long edge to 2048px for fast upload.
    """
    ext = os.path.splitext(image_path)[1].lower().replace('.', '')
    default_mime = "image/jpeg" if ext in ("jpg", "jpeg") else (f"image/{ext}" if ext else "image/jpeg")

    try:
        with Image.open(image_path) as img:
            exif_before = img.getexif().get(274, 1)
            upright = ImageOps.exif_transpose(img)
            changed = (exif_before != 1) or (upright.size != img.size)

            if exif_before == 1:
                angle = _detect_sideways_rotation_angle(upright.convert("L"))
                if angle == 270:
                    upright = upright.transpose(Image.Transpose.ROTATE_270)
                    changed = True
                elif angle == 90:
                    upright = upright.transpose(Image.Transpose.ROTATE_90)
                    changed = True

            if max(upright.size) > _MAX_OCR_EDGE_PX:
                upright.thumbnail((_MAX_OCR_EDGE_PX, _MAX_OCR_EDGE_PX), Image.Resampling.LANCZOS)
                changed = True

            if not changed:
                with open(image_path, "rb") as f:
                    return f.read(), default_mime

            buf = io.BytesIO()
            fmt = "PNG" if ext == "png" else "JPEG"
            if fmt == "JPEG" and upright.mode not in ("RGB", "L"):
                upright = upright.convert("RGB")
            save_kwargs = {"quality": 85, "optimize": True} if fmt == "JPEG" else {}
            upright.save(buf, format=fmt, **save_kwargs)
            return buf.getvalue(), ("image/png" if fmt == "PNG" else "image/jpeg")
    except Exception:
        with open(image_path, "rb") as f:
            return f.read(), default_mime

def transcribe_with_gemini(image_path, api_key=None):
    """
    Transcribes handwritten text, mathematical equations (LaTeX), and diagrams (Mermaid)
    from an image using the Gemini Interactions API (gemini-3.6-flash / 3.5-flash) with LLMOps telemetry.
    """
    start_time = time.time()
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        print("[OCR] No Gemini API key provided. Using local PyTorch engine.")
        return None

    print("[OCR] Transcribing with Gemini Interactions API (Multi-Modal Math & Diagram Engine)...")

    prompt = (
        "You are an expert multi-modal academic handwriting transcription assistant.\n"
        "First verify the page orientation (if handwritten lines are sideways or rotated, orient them upright mentally), then carefully transcribe all handwritten and printed text, mathematical equations, tables, diagrams, and statistical plots into ONE complete, well-organized note.\n\n"
        "Formatting & Extraction Rules:\n"
        "1. MAIN HEADING: Put the main topic/heading on the very first line (e.g. # Advanced Exploratory Data Analysis).\n"
        "2. ACCURACY & NUMBERS: Accurately decipher cursive handwriting, bullets, exponents (e.g. write `$10^9$` not `109`), and fractions. Do NOT invent or alter values, and preserve mathematical/ML tokens (`min`, `max`, `fn`, `exp`, `log`, `cov`, `var`, `avg`, `diff`) verbatim.\n"
        "3. TABLES & MATRICES: Transcribe all handwritten tables, contingency tables, and confusion matrices as GitHub-Flavored Markdown tables (`| Col1 | Col2 |` with `| --- | --- |`). Double-check row totals, column totals, and grand totals against the digits in the table so numbers like `50` vs `80` or `1050` vs `1080` are read accurately. Leave blank cells empty rather than shifting columns. Never use `&nbsp;` or HTML tags.\n"
        "4. MATHEMATICAL EQUATIONS (LaTeX): Convert all handwritten equations, variables, Greek letters, bars (`\\bar{x}`), hats (`\\hat{y}`), summations, integrals, fractions, and matrices into standard LaTeX/KaTeX:\n"
        "   - Use `$equation$` for inline math and `$$equation$$` on separate lines for display equations.\n"
        "   - Never use Unicode combining marks or Unicode subscripts inside text or code blocks; always use LaTeX (`$\\bar{x}$`, `$w_1$`) in prose or plain ASCII (`x_bar`, `w1`) inside diagrams/charts.\n"
        "5. STRUCTURAL DIAGRAMS vs. QUANTITATIVE PLOTS:\n"
        "   - Use `mermaid` ONLY for structural/relational diagrams (flowcharts, ML pipelines, decision trees, neural network layers, state machines, hierarchies). Keep node labels plain readable ASCII (no LaTeX backslashes, no `&nbsp;`, no inline `style` statements):\n"
        "     ```mermaid\n"
        "     flowchart TD\n"
        "         A[Raw Data] --> B[Preprocessing]\n"
        "     ```\n"
        "   - NEVER force statistical charts, XY curves, scatter plots, boxplots, histograms, ROC curves, elbow curves, bias-variance tradeoffs, cost parabolas, or vector geometry into `graph TD` boxes.\n"
        "   - Instead, transcribe EVERY quantitative plot/curve/geometry sketch as a clean `chart` JSON block using one of these exact types (`line`, `scatter`, `boxplot`, `bar`, `vectors`):\n"
        "     ```chart\n"
        "     {\"type\": \"line\", \"title\": \"Prediction Error vs Model Complexity\", \"xLabel\": \"Model Complexity\", \"yLabel\": \"Prediction Error\", \"series\": [{\"name\": \"Training Data\", \"smooth\": true, \"points\": [[1,8],[3,4],[5,1.5],[8,0.5]]}, {\"name\": \"Testing Data\", \"smooth\": true, \"points\": [[1,8.5],[3,4.2],[5,2.5],[8,7.5]]}]}\n"
        "     ```\n"
        "     For scatter plots (`\"type\": \"scatter\"`), include `\"points\": [[x,y], ...]` or `\"pointLabels\": [{\"x\": 2, \"y\": 8, \"label\": \"Linear Regression\"}]` and optional `\"crosshairs\": {\"x\": 5, \"y\": 5, \"xLabel\": \"x_bar\", \"yLabel\": \"y_bar\"}` or `\"trendLine\": [[x1,y1],[x2,y2]]`.\n"
        "     For boxplots (`\"type\": \"boxplot\"`), include `\"boxes\": [{\"label\": \"X\", \"min\": 10, \"q1\": 25, \"median\": 50, \"q3\": 75, \"max\": 90, \"outliers\": [98, 105]}]`, `\"axisLabel\": \"Value\"`.\n"
        "     For histograms/bars (`\"type\": \"bar\"`), include `\"xLabel\"`, `\"yLabel\"`, `\"labels\": [...]`, `\"values\": [...]`.\n"
        "     For 2D vector/angle geometry (`\"type\": \"vectors\"`), include `\"vectors\": [{\"label\": \"w1\", \"x\": 3, \"y\": 4}, {\"label\": \"w2\", \"x\": 5, \"y\": 0}]`, optional `\"angleLabel\": \"theta\"`.\n"
        "     For ROC/AUC curves, set `\"areaFill\": true` on curve series.\n"
        "6. EXPAND CASUAL SHORTHAND: Expand casual handwritten English shorthand (e.g. `w/`, `b/c`, `mgmt`, `reqs`) into clear English, while keeping math/ML terms intact.\n"
        "7. STRUCTURE & OUTPUT ONLY: Organize with Markdown headers (`##`, `###`) and bullet points. Return ONLY the transcribed note without intro or outro."
    )

    image_bytes, mime_type = _prepare_image_bytes_for_ocr(image_path)
    b64_image = base64.b64encode(image_bytes).decode('utf-8')

    p_tokens = int(len(prompt.split()) * 1.3) + 258  # 258 image tokens estimate
    now = time.time()
    deadline = start_time + 45.0
    sdk_unavailable = False
    tried_and_rejected = set()

    def _gen_config_for(model_name):
        if model_name == "gemini-3.5-flash-lite":
            return {"thinking_level": "minimal"}
        if model_name.startswith("gemini-3.") or model_name.startswith("gemini-4"):
            return {"thinking_level": "low"}
        return None

    # Method 1: Google GenAI SDK Interactions API
    try:
        from google import genai
        client = genai.Client(api_key=key, http_options={"timeout": 22000})
    except Exception as sdk_init_err:
        print(f"[OCR] GenAI SDK init skipped: {sdk_init_err}")
        client = None
        sdk_unavailable = True

    if client is not None:
        for model_name in CANDIDATE_GEMINI_MODELS:
            if time.time() >= deadline:
                print("[OCR] Per-page Gemini time budget reached; stopping retries.")
                break
            if model_name in _MODEL_RATE_LIMIT_COOLDOWNS and _MODEL_RATE_LIMIT_COOLDOWNS[model_name] > now:
                continue
            try:
                kwargs = {
                    "model": model_name,
                    "input": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image",
                            "data": b64_image,
                            "mime_type": mime_type
                        }
                    ],
                    "timeout": 22.0,
                }
                gen_cfg = _gen_config_for(model_name)
                if gen_cfg:
                    kwargs["generation_config"] = gen_cfg

                interaction = client.interactions.create(**kwargs)
                if interaction and interaction.output_text:
                    latency_ms = int((time.time() - start_time) * 1000)
                    result_text = interaction.output_text.strip()
                    c_tokens = int(len(result_text.split()) * 1.3)
                    log_llm_telemetry(
                        request_type="ocr_transcription",
                        model_used=model_name,
                        is_fallback=False,
                        latency_ms=latency_ms,
                        prompt_tokens=p_tokens,
                        completion_tokens=c_tokens,
                        total_tokens=p_tokens + c_tokens,
                        estimated_cost_usd=round((p_tokens * 0.000075 + c_tokens * 0.0003) / 1000, 6),
                        status="success"
                    )
                    print(f"[OCR] Successfully transcribed with GenAI Interactions API ({model_name}) in {latency_ms}ms!")
                    return result_text
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "rate limit" in err_str or "too_many_requests" in err_str:
                    _MODEL_RATE_LIMIT_COOLDOWNS[model_name] = time.time() + 7200
                    print(f"[OCR] Model {model_name} rate limit reached. Auto-cooling down for 2h.")
                if any(code in err_str for code in ("400", "403", "404", "429", "invalid", "not found")):
                    tried_and_rejected.add(model_name)
                print(f"[OCR] GenAI Interactions ({model_name}) attempt: {e}")

    # Method 2: Direct Google AI Studio Interactions REST Endpoint (only if SDK unavailable or time remains)
    if sdk_unavailable or time.time() < deadline:
        for model_name in CANDIDATE_GEMINI_MODELS:
            if time.time() >= deadline:
                break
            if model_name in tried_and_rejected:
                continue
            if model_name in _MODEL_RATE_LIMIT_COOLDOWNS and _MODEL_RATE_LIMIT_COOLDOWNS[model_name] > now:
                continue
            try:
                url = "https://generativelanguage.googleapis.com/v1beta/interactions"
                payload = {
                    "model": model_name,
                    "input": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image",
                            "data": b64_image,
                            "mime_type": mime_type
                        }
                    ]
                }
                gen_cfg = _gen_config_for(model_name)
                if gen_cfg:
                    payload["generation_config"] = gen_cfg

                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode('utf-8'),
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": key,
                        "Api-Revision": "2026-05-20"
                    }
                )
                with urllib.request.urlopen(req, timeout=22) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                    steps = data.get("steps", [])
                    output_texts = []
                    for step in steps:
                        if step.get("type") == "model_output":
                            for c in step.get("content", []):
                                if c.get("type") == "text" and "text" in c:
                                    output_texts.append(c["text"])
                    latency_ms = int((time.time() - start_time) * 1000)
                    if output_texts:
                        transcribed = "\n".join(output_texts).strip()
                        c_tokens = int(len(transcribed.split()) * 1.3)
                        log_llm_telemetry(
                            request_type="ocr_transcription",
                            model_used=model_name,
                            is_fallback=False,
                            latency_ms=latency_ms,
                            prompt_tokens=p_tokens,
                            completion_tokens=c_tokens,
                            total_tokens=p_tokens + c_tokens,
                            estimated_cost_usd=round((p_tokens * 0.000075 + c_tokens * 0.0003) / 1000, 6),
                            status="success"
                        )
                        print(f"[OCR] Successfully transcribed via direct Interactions REST ({model_name}) in {latency_ms}ms!")
                        return transcribed
                    if "output_text" in data and data["output_text"]:
                        transcribed = data["output_text"].strip()
                        c_tokens = int(len(transcribed.split()) * 1.3)
                        log_llm_telemetry(
                            request_type="ocr_transcription",
                            model_used=model_name,
                            is_fallback=False,
                            latency_ms=latency_ms,
                            prompt_tokens=p_tokens,
                            completion_tokens=c_tokens,
                            total_tokens=p_tokens + c_tokens,
                            estimated_cost_usd=round((p_tokens * 0.000075 + c_tokens * 0.0003) / 1000, 6),
                            status="success"
                        )
                        print(f"[OCR] Successfully transcribed via direct Interactions REST ({model_name}) in {latency_ms}ms!")
                        return transcribed
            except urllib.error.HTTPError as http_err:
                err_body = http_err.read().decode('utf-8', errors='ignore')
                print(f"[OCR] Interactions REST {model_name} HTTP {http_err.code}: {err_body}")
                if http_err.code == 429:
                    _MODEL_RATE_LIMIT_COOLDOWNS[model_name] = time.time() + 7200
                    print(f"[OCR] Model {model_name} rate limit (429) hit. Auto-cooling down for 2h.")
            except Exception as rest_err:
                print(f"[OCR] Interactions REST {model_name} error: {rest_err}")

    print("[OCR] All Gemini transcription attempts failed. Falling back to local PyTorch OCR.")
    return None

def extract_handwriting_text(image_path, api_key=None):
    """
    Primary handwriting transcription engine with automatic zero-downtime hybrid fallback.
    Tries Gemini Vision first (if API key available), then falls back to local PyTorch EasyOCR + NLP corrector.
    """
    start_time = time.time()
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()

    gemini_text = transcribe_with_gemini(image_path, api_key)
    if gemini_text:
        return gemini_text

    # Local PyTorch EasyOCR Fallback
    raw_text = ""
    fallback_reason = "no_api_key" if not key else "gemini_api_unavailable"
    reader = get_ocr_reader()
    if reader:
        try:
            results = reader.readtext(image_path, detail=0, paragraph=True)
            if results:
                raw_text = "\n\n".join([r.strip() for r in results if r.strip()])
        except Exception as e:
            print(f"[OCR] Local OCR error: {e}")

    if not raw_text:
        try:
            import pytesseract
            with Image.open(image_path) as img:
                raw_text = pytesseract.image_to_string(img).strip()
        except Exception:
            pass

    latency_ms = int((time.time() - start_time) * 1000)
    
    if not raw_text:
        log_llm_telemetry(
            request_type="ocr_transcription",
            model_used="pytorch-easyocr-local",
            is_fallback=True,
            fallback_reason=fallback_reason,
            latency_ms=latency_ms,
            status="error",
            error_message="No text detected by local OCR engine"
        )
        return ""

    corrected = correct_ocr_handwriting_errors(raw_text)
    expanded = expand_abbreviations_and_shortforms(corrected)

    c_tokens = int(len(expanded.split()) * 1.3)
    log_llm_telemetry(
        request_type="ocr_transcription",
        model_used="pytorch-easyocr-local",
        is_fallback=True,
        fallback_reason=fallback_reason,
        latency_ms=latency_ms,
        completion_tokens=c_tokens,
        total_tokens=c_tokens,
        status="fallback"
    )
    return expanded

def segment_text_into_notes(extracted_text, original_filename="", metadata=None):
    """
    Keeps everything from one image in ONE single complete note.
    Extracts the main title from the first heading line while preserving all content.
    """
    text = (extracted_text or "").strip()
    clean_base = os.path.splitext(original_filename)[0].replace('_', ' ').replace('-', ' ').title() if original_filename else "Extracted Note"

    if not text:
        return [{
            "title": clean_base,
            "content": f"Notes extracted from {original_filename or 'image'}.\n\nAdd your annotations here.",
            "tags": ["notes", "extracted"],
            "segment_index": 0
        }]

    # Extract first line as title candidate
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    first_line = lines[0] if lines else clean_base
    title_candidate = re.sub(r'^[#0-9\.\-\*\:\s]+', '', first_line).strip()
    
    # If first line has a colon, take before colon or clean title
    if ":" in title_candidate and len(title_candidate.split(":")[0]) > 4:
        title_candidate = title_candidate.split(":")[0].strip()

    if len(title_candidate) > 50:
        title_candidate = title_candidate[:47] + "..."

    final_title = title_candidate.title() if title_candidate else clean_base

    # Generate smart tags based on text content
    tags = ["notes"]
    lower_text = text.lower()
    if any(k in lower_text for k in ["statistic", "data", "analysis", "parameter", "sample", "inferential", "descriptive"]):
        tags.append("statistics")
    if any(k in lower_text for k in ["action", "todo", "task", "assign"]):
        tags.append("action-items")
    if any(k in lower_text for k in ["architecture", "database", "system", "design", "api"]):
        tags.append("engineering")
    if any(k in lower_text for k in ["summary", "key", "takeaway", "conclusion"]):
        tags.append("summary")

    # Return ONE single complete note for the whole page
    return [{
        "title": final_title,
        "content": text,
        "tags": list(set(tags)),
        "segment_index": 0
    }]
