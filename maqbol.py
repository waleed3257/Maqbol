# ════════════════════════════════════════════════════════════
# مقبول (Maqbol) — مساعد القبول والتسجيل
#
# يُشغَّل هذا الملف كاملًا من الأعلى إلى الأسفل مع كل سؤال، مثل خلية Colab.
# الواجهة (index.html) تضع هذه المتغيرات قبل تشغيله:
#     user_message   سؤال المستخدم
#     provider       "Hosted" أو "Local"
#     api_key        مفتاح OpenRouter (أو "" لاستخدام المفتاح التجريبي)
#     model          النموذج المختار من القائمة
# ════════════════════════════════════════════════════════════

import re
import json
import math
import time
import asyncio
from pathlib import Path

# ① Settings ──────────────────────────────────────────────────
project_name = "Maqbol"
policies_file = "policies.md"

# المفتاح الافتراضي: يبقى فارغًا هنا دائمًا. لا تكتب المفتاح في الكود، لأن أي مفتاح
# في مستودع عام يكتشفه GitHub ويُلغيه OpenRouter (هذا ما حدث مع المفتاح الأول).
# عند النشر يضع GitHub Actions المفتاح هنا من GitHub Secrets (OPENROUTER_API_KEY)،
# انظر .github/workflows/pages.yml. وإذا كتب المستخدم مفتاحه في الإعدادات يُستخدم مفتاحه.
test_api_key = ""

if not api_key:
    api_key = test_api_key

# النماذج المجانية المتاحة في قائمة الاختيار
models_list = [
    "nvidia/nemotron-3.5-lightning:free",    # الافتراضي: الأسرع
    "meta/muse-ember-1.1:free",
    "z-ai/glm-5.3:free",
    "google/gemma-4-26b-a4b-it:free"
]

if model not in models_list:
    model = models_list[0]

# التفكير (reasoning) ملغى لتسريع الرد، فالإجابة من نص جاهز ولا تحتاج تحليلًا.
# لكن هذين النموذجين يشترطانه ويرفضان إلغاءه (خطأ 400)، فنعطيهما أقل قدر: effort low
reasoning_required = ["meta/muse-ember-1.1:free", "z-ai/glm-5.3:free"]

# Day 1 · Lab 2 — Hosted & Local Endpoints
providers = {
    "Hosted": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": api_key,
        "model": model,
        "fallback_model": "openrouter/free"
    },
    "Local": {
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key": None,
        "model": "qwen3:0.6b",
        "fallback_model": "qwen3:0.6b"
    }
}

# Day 3 · Lab 2 — BM25
top_k = 5          # 5 مقاطع حتى يجد السؤال المركّب (موعد + رسوم) كل أجزائه
k1 = 1.5
b = 0.75

# Day 3 · Lab 3-4 — Abstention
threshold = 1.5

# Day 1 · Lab 3-4 — Timeout, Retry & Fallback
timeout = 30
max_attempts = 3
base_delay = 1
output_tokens_limit = 1000

not_found = "المعلومة غير متوفرة، يرجى التواصل مع شؤون الطلاب."
scope_rule = "أستطيع المساعدة فقط في خدمات القبول والتسجيل."

# كلمات شائعة لا تفيد البحث (مكتوبة بعد التوحيد: على ← علي)
# ملاحظة: "متي" ليست هنا عمدًا، لأنها تدل على سؤال عن موعد وتطابق كلمات فقرات المواعيد
stopwords = (
    "كم ما ماهي ماهو هل في من عن علي الي او و هي هو كيف اين وين لي "
    "ابي ابغي اريد ممكن عندي اليوم الان "
    "the a an is are to of for in my i can how what when do does much many"
).split()

print("Project:", project_name)
print("User Message:", user_message)
print("Provider:", provider)
print("Model:", model if provider == "Hosted" else providers["Local"]["model"])


# ② Code 1 — Arabic Normalisation (Day 3 · Lab 1) ────────────
def normalise(text):

    text = text.translate(str.maketrans(
        "٠١٢٣٤٥٦٧٨٩", "0123456789"))

    text = re.sub(r"[ً-ْـ]", "", text)

    text = re.sub("[أإآ]", "ا", text)

    text = text.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")

    return text.lower()


def tokenize(text):

    words = []

    for word in re.findall(r"\w+", normalise(text)):

        if word in stopwords:
            continue

        # حذف "و" العطف قبل كلمة شائعة: ومتي ← متي
        if word[1:] in stopwords and word.startswith("و"):
            continue

        # حذف "ال" وما يشبهها من بداية الكلمة: الرسوم ← رسوم
        word = re.sub(r"^(وال|بال|كال|فال|لل|ال)(?=\w\w)", "", word)

        # حذف "ها" من آخر الكلمة الطويلة: ادفعها ← ادفع
        if len(word) > 4:
            word = re.sub(r"ها$", "", word)

        if len(word) > 1 and word not in stopwords:
            words.append(word)

    return words


print("Normalised:", normalise(user_message))
print("Query Words:", tokenize(user_message))


# ③ Code 2 — Chunk by Section (Day 3 · Lab 1) ────────────────
# كل فقرة تبدأ بـ "### [Pxx.y] عنوان" تصبح مقطعًا واحدًا
policies_text = Path(policies_file).read_text(encoding="utf-8")

chunks = []
section = None

for line in policies_text.split("\n"):

    heading = re.match(r"^### \[(P\d{2}\.\d+)\] (.+)$", line)
    meta = re.match(r"^> الحالة: (\S+) \| كلمات: (.+)$", line)

    if heading:
        section = {
            "ref": heading[1],
            "heading": heading[2],
            "status": "",
            "keywords": "",
            "text": ""
        }
        chunks.append(section)

    elif line.startswith("#") or line.startswith("---"):
        section = None

    elif section and meta:
        section["status"] = meta[1]
        section["keywords"] = meta[2]

    elif section and line.strip():
        section["text"] += line.strip() + " "

print("Chunks:", len(chunks))


# ④ Code 3 — Keyword Search with BM25 (Day 3 · Lab 2) ────────
# الفقرات "الملغاة" لا تدخل البحث
documents = {}

for section in chunks:
    if section["status"] == "سارية":
        documents[section["ref"]] = section

tokens = [
    tokenize(s["heading"] + " " + s["keywords"] + " " + s["text"])
    for s in documents.values()
]
query = tokenize(user_message)

N = len(tokens)
avgdl = sum(len(doc) for doc in tokens) / N

results = []

for ref, doc in zip(documents, tokens):
    score = 0

    for word in set(query):
        tf = doc.count(word)
        df = sum(word in d for d in tokens)

        idf = math.log(1 + (N - df + 0.5) / (df + 0.5))

        score += idf * (tf * (k1 + 1)) / (
            tf + k1 * (1 - b + b * len(doc) / avgdl)
        )

    results.append((ref, score))

results.sort(key=lambda x: x[1], reverse=True)
top_results = results[:top_k]

# نرسل للنموذج المقاطع المرتبطة فعلًا فقط (درجتها لا تقل عن الحد)،
# وإلا لخّص النموذج مقاطع لم يُسأل عنها فطالت الإجابة
relevant_results = [(ref, score) for ref, score in top_results if score >= threshold]

print("Top K:", [(ref, round(score, 2)) for ref, score in top_results])
print("Sent to Model:", [ref for ref, score in relevant_results])


# ⑤ Code 4 — Abstention Rule (Day 3 · Lab 3-4) ───────────────
top_ref, top_score = top_results[0]

if top_score < threshold:
    mode = "abstain"                     # لا نستدعي النموذج: يوفّر التكلفة ويمنع التخمين
    reply = scope_rule + "\n" + not_found

elif provider == "Hosted" and not api_key:
    mode = "offline"                     # بدون مفتاح: نعرض نص السياسة كما هو
    reply = documents[top_ref]["text"] + f"[{top_ref}]"

    second_ref, second_score = top_results[1]
    if second_score >= top_score * 0.8:
        reply += "\n" + documents[second_ref]["text"] + f"[{second_ref}]"

else:
    mode = "llm"
    reply = ""

print("Threshold:", threshold)
print("Top Score:", round(top_score, 2))
print("Decision:", mode)


# ⑥ Code 5 — Passages with Identifiers and Citations (Day 3 · Lab 3-4)
# Day 1 · Lab 3-4 — Prompt Versioning: هذه التعليمات هي الإصدار V1
rules = f"""أنت "مقبول"، مساعد ذكاء اصطناعي لخدمات القبول والتسجيل في المدرسة الأهلية.
القواعد:
1. أجب فقط من المقاطع المرفقة، ولا تضف أي معلومة من خارجها، ولا تستنتج ما ليس مكتوبًا.
2. ضع رقم المرجع بين قوسين مربعين بعد كل معلومة، مثل [P02.1].
3. إذا لم تجد الإجابة (أو جزءًا منها) في المقاطع فقل حرفيًا: "{not_found}"
4. إذا كان السؤال خارج القبول والتسجيل والرسوم فقل حرفيًا: "{scope_rule}"
5. أجب عن السؤال المطروح فقط، في جملة أو جملتين، بلا مقدمة ولا قائمة نقاط، ولا تذكر معلومات لم يُسأل عنها.
6. أجب بلغة السؤال."""

passages = ""

for ref, score in relevant_results:
    passages += f"[{ref}] {documents[ref]['heading']}: {documents[ref]['text']}\n"

prompt = f"المقاطع:\n{passages}\nالسؤال: {user_message}\n\nتذكّر: أجب باختصار عمّا سُئلت عنه فقط، وضع رقم المرجع مثل [P02.1] بعد كل معلومة."


# ⑦ Code 6 — Retry, Backoff & Fallback (Day 1 · Lab 3-4) ─────
model_used = None
input_tokens = 0
output_tokens = 0
latency = 0

if mode == "llm":

    from pyodide.http import pyfetch     # الاتصال بالإنترنت من داخل المتصفح

    config = providers[provider]

    headers = {"Content-Type": "application/json"}
    if config["api_key"]:
        headers["Authorization"] = "Bearer " + config["api_key"]

    # 3 محاولات بالنموذج الأساسي، ثم محاولة أخيرة بالنموذج البديل
    attempt_models = [config["model"]] * max_attempts + [config["fallback_model"]]

    for i, attempt_model in enumerate(attempt_models):

        body = {
            "model": attempt_model,
            "messages": [
                {"role": "system", "content": rules},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": output_tokens_limit,
            "reasoning": {"effort": "low"} if attempt_model in reasoning_required else {"enabled": False}
        }

        start = time.perf_counter()

        try:
            response = await asyncio.wait_for(
                pyfetch(config["base_url"] + "/chat/completions",
                        method="POST", headers=headers, body=json.dumps(body)),
                timeout
            )
            status = response.status
        except asyncio.TimeoutError:
            status = 408
        except Exception:
            status = 503

        print("Attempt:", i + 1, "| Model:", attempt_model, "| Status:", status)

        if status == 200:
            data = await response.json()
            latency = time.perf_counter() - start
            model_used = attempt_model

            reply = data["choices"][0]["message"]["content"] or ""
            reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()

            # Day 1 · Lab 2 — Usage
            input_tokens = data.get("usage", {}).get("prompt_tokens", 0)
            output_tokens = data.get("usage", {}).get("completion_tokens", 0)

            if reply:
                break

            # إجابة فارغة: النموذج صرف التوكنز في التفكير، فنعاملها كفشل ونعيد المحاولة
            status = 204
            print("Empty Reply")

        # 204 = إجابة فارغة (رمز خاص بنا)، والبقية أخطاء مؤقتة من الخادم
        if status not in [204, 408, 429, 500, 502, 503, 504]:
            print("Stop: Fix the error")

            # المفتاح غير صالح (401) أو أي خطأ آخر: نعرض نص السياسة كما هو بدل رسالة الخطأ
            mode = "offline"
            reply = documents[top_ref]["text"] + f"[{top_ref}]"
            reply += f"\n\n(تنبيه: مفتاح API غير صالح — خطأ {status}. أضف مفتاحك من الإعدادات لتحصل على إجابات النموذج.)"
            break

        if i < len(attempt_models) - 1:
            delay = base_delay * 2**i
            print("Retry After:", delay, "sec")
            await asyncio.sleep(delay)

    else:
        # فشلت كل المحاولات (مثل 429: انتهى الحد اليومي للنماذج المجانية): نعرض نص السياسة كما هو
        mode = "offline"
        reply = documents[top_ref]["text"] + f"[{top_ref}]"
        reply += f"\n\n(تنبيه: النموذج غير متاح الآن — خطأ {status}، فعرضنا نص السياسة كما هو.)"


# ⑧ Code 7 — Citation Checker (Day 3 · Lab 3-4) ──────────────
citations = re.findall(r"\[(P\d{2}\.\d+)\]", reply)

all_refs = [s["ref"] for s in chunks]
given_refs = [ref for ref, score in relevant_results]
active_refs = list(documents)

checks = {}
citation_decision = ""

if mode == "llm":

    refused = not_found in reply or scope_rule in reply

    checks = {
        "Cited": len(citations) > 0 or refused,
        "Exists": all(ref in all_refs for ref in citations),
        "Given": all(ref in given_refs for ref in citations),
        "In Force": all(ref in active_refs for ref in citations)
    }

    citation_decision = "Accepted" if all(checks.values()) else "Rejected"

    if citation_decision == "Rejected":
        reply += "\n\nالنص الرسمي: " + documents[top_ref]["text"] + f"[{top_ref}]"

    for name, result in checks.items():
        print(name, ":", result)
    print("Citation Decision:", citation_decision)


# ⑨ Results ───────────────────────────────────────────────────
print("Model Used:", model_used)
print("Latency:", round(latency, 2), "sec")
print("Input Tokens:", input_tokens, "| Output Tokens:", output_tokens)
print("Reply:", reply)

# الواجهة تقرأ هذا المتغير وتعرضه
result_json = json.dumps({
    "reply": reply,
    "mode": mode,
    "model_used": model_used,
    "latency": round(latency, 2),
    "input_tokens": input_tokens,
    "output_tokens": output_tokens,
    "top_score": round(top_score, 2),
    "threshold": threshold,
    "top_results": [
        {"ref": ref, "heading": documents[ref]["heading"], "score": round(score, 2)}
        for ref, score in top_results
    ],
    "checks": checks,
    "citation_decision": citation_decision
}, ensure_ascii=False)
