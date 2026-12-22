"""Local BGE embeddings. Only the shared recipe catalog belongs in Chroma."""
import logging
import os
import re
from threading import RLock
from time import monotonic

from .config import ROOT
from .intents import EMPTY_COMMAND, MEAL_MARKERS, MEAL_WORDS, strip_lead_in
from .planner import DIET_EXCLUSIONS, MEAL_NAMES
from .recipe_tags import RecipeVocabulary
from .semantic_policy import CLINICAL_CUE, DESCRIPTIVE_NEGATION, HARD_CUE, OUTSIDE_SCOPE, TEXTURE

logger = logging.getLogger(__name__)
MODEL = "bge-small-zh-v1.5"
DESCRIPTORS = {
    "软口感": "软糯 软烂 容易咀嚼 入口柔软",
    "粥类": "热乎乎的粥 稀饭 暖胃",
    "汤羹类": "热汤 汤汤水水 暖和",
    "面条类": "面条 面食",
    "蒸制": "清蒸 蒸菜",
    "炖煮": "炖煮 热乎",
}


def eligible(text):
    # Similarity to an allergen mention is unsafe as a positive ranking signal.
    evidence = DESCRIPTIVE_NEGATION.sub("", text)
    return (len(text.strip()) >= 2 and not HARD_CUE.search(evidence)
            and not re.fullmatch(EMPTY_COMMAND, strip_lead_in(text))
            and not re.search(r"不要|不想|不爱|不喜欢|不需要|不安排|不放|别加|避开|去掉|不带|忌|无糖|无麸|"
                              r"纯素|植物性饮食|跳过|取消|不用|过敏|除外|不适合|不碰|不接受|别放|没有|去除|别来|"
                              r"避免|拒绝|不加|不能|不可以|别有|无(?!负担)|别太辣|不太辣", evidence)
            and not CLINICAL_CUE.search(text) and not OUTSIDE_SCOPE.search(text))


def meal_scope(text, default=None):
    scopes = {MEAL_WORDS[m.group()] for m in MEAL_MARKERS.finditer(text)}
    return next(iter(scopes)) if len(scopes) == 1 else default


def categories(dish):
    return {i["category"] for i in dish["ingredients"]}


def rerank(text, pairs, rows, limit):
    """Refine semantic neighbours with verifiable recipe attributes."""
    checks = []
    if re.search("汤|羹", text):
        checks.append(lambda d: re.search("汤|羹", d["name"] + d["description"]))
    elif re.search("粥|稀饭|喝点稀", text):
        checks.append(lambda d: "粥" in d["name"])
    if TEXTURE.search(text):
        soft = RecipeVocabulary(rows.values()).tags["软口感"]
        checks.append(lambda d: d["id"] in soft)
    elif re.search("嚼劲|筋道", text):
        checks.append(lambda d: re.search("嚼劲|筋道", d["name"] + d["description"]))
    elif "脆" in text:
        checks.append(lambda d: "脆" in d["name"] + d["description"])
    if re.search("清爽|清淡|口味淡", text):
        checks.append(lambda d: d["flavor"] == "清淡")
    if re.search("微辣|吃辣|辣一点|辣点|偏辣|香辣", text):
        checks.append(lambda d: d["flavor"] == "微辣")
    if re.search("素的|素食|吃素|素菜", text):
        checks.append(lambda d: not categories(d) & DIET_EXCLUSIONS["vegetarian"])
    if re.search("海鲜|鱼虾|水产", text):
        checks.append(lambda d: "seafood" in categories(d))
    if re.search("少油|不油腻|别太油", text):
        checks.append(lambda d: sum(i["grams"] for i in d["ingredients"] if i["category"] == "oil") <= 5)
    if re.search("高蛋白|补充?蛋白|蛋白质多", text):
        checks.append(lambda d: d["protein"] >= 25)
    if re.search("低脂|少脂肪", text):
        checks.append(lambda d: 9 * d["fat"] <= 0.25 * d["kcal"])
    ranked = [(distance, rows[key]) for key, distance in pairs if key in rows
              and all(check(rows[key]) for check in checks)]
    if not ranked:
        return []
    cutoff = min(0.51 if checks else 0.45, ranked[0][0] + 0.065)
    return [dish for distance, dish in ranked if distance <= cutoff][:limit]


def documents(catalog):
    recipes = RecipeVocabulary(catalog)
    for dish in catalog:
        tags = [DESCRIPTORS.get(tag, tag) for tag, ids in recipes.tags.items() if dish["id"] in ids]
        if dish["flavor"] == "清淡":
            tags.append("清爽 口味温和")
        if dish["flavor"] == "微辣":
            tags.append("香辣 辣一点")
        kinds = categories(dish)
        if "seafood" in kinds:
            tags.append("海鲜 水产")
        if not kinds & DIET_EXCLUSIONS["vegetarian"]:
            tags.append("素食")
        if dish["protein"] >= 25:
            tags.append("高蛋白 补充蛋白质")
        if 9 * dish["fat"] <= 0.25 * dish["kcal"]:
            tags.append("低脂 少脂肪")
        if "oil" not in kinds:
            tags.append("少油 不油腻")
        ingredients = "、".join(i["name"] for i in dish["ingredients"])
        yield str(dish["id"]), " ".join((MEAL_NAMES[dish["meal"]], dish["name"], dish["flavor"],
                                        dish["description"], ingredients, *tags))


class LocalEncoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        path = ROOT / "runtime" / "models" / MODEL
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.enable_padding()
        self.tokenizer.enable_truncation(max_length=192)
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path / "model.onnx"), options, providers=["CPUExecutionProvider"])

    def __call__(self, texts):
        import numpy as np

        encodings = self.tokenizer.encode_batch(texts)
        inputs = {name: np.asarray([getattr(item, attr) for item in encodings], dtype=np.int64)
                  for name, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                     ("token_type_ids", "type_ids"))}
        vectors = self.session.run(None, inputs)[0][:, 0, :]
        return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).tolist()


class DishSearch:
    def __init__(self, directory):
        self.directory = directory
        self.lock = RLock()
        self.encoder = self.collection = self.client = self.indexed = None
        self.retry_at = 0
        self.state = "starting"

    def status(self):
        return {"engine": "chromadb", "model": MODEL, "state": self.state, "count": len(self.indexed or {})}

    def close(self):
        with self.lock:
            if self.client is not None:
                try:
                    self.client.close()
                except Exception:
                    logger.warning("Could not close the local Chroma client.", exc_info=True)
            self.encoder = self.collection = self.client = self.indexed = None

    def _open(self):
        if self.collection is not None:
            return
        if self.encoder is None:
            self.encoder = LocalEncoder()
        import chromadb
        from chromadb.config import Settings
        options = Settings(anonymized_telemetry=False)
        if os.environ.get("FOOD_CHROMA_IN_MEMORY") == "1":
            self.client = chromadb.EphemeralClient(settings=options)
        else:
            self.client = chromadb.PersistentClient(path=str(self.directory), settings=options)
        self.collection = self.client.get_or_create_collection(
            name="dishes_bge_zh_v1", embedding_function=None, configuration={"hnsw": {"space": "cosine"}})

    def _sync(self, catalog):
        current = dict(documents(catalog))
        if self.indexed is None:
            saved = self.collection.get(include=["documents"])
            self.indexed = dict(zip(saved["ids"], saved["documents"]))
        obsolete = self.indexed.keys() - current.keys()
        if obsolete:
            self.collection.delete(ids=list(obsolete))
        changed = [key for key, doc in current.items() if self.indexed.get(key) != doc]
        meals = {str(d["id"]): d["meal"] for d in catalog}
        for start in range(0, len(changed), 24):
            ids = changed[start:start + 24]
            batch = [current[key] for key in ids]
            self.collection.upsert(ids=ids, documents=batch, embeddings=self.encoder(batch),
                                   metadatas=[{"meal": meals[key]} for key in ids])
        self.indexed = current

    def search(self, catalog, text="", meal=None, limit=16):
        """An empty query primes the index. SQL always supplies the actual result rows."""
        with self.lock:
            if monotonic() < self.retry_at:
                return []
            try:
                self._open()
                self._sync(catalog)
                self.state = "ready"
                if not text or not eligible(text):
                    return []
                meal = meal or meal_scope(text)
                rows = {str(d["id"]): d for d in catalog if not meal or d["meal"] == meal}
                if not rows:
                    return []
                result = self.collection.query(query_embeddings=self.encoder([text]),
                                               n_results=min(max(limit, 64), len(rows)),
                                               where={"meal": meal} if meal else None, include=["distances"])
                pairs = list(zip(result["ids"][0], result["distances"][0]))
                return rerank(text, pairs, rows, limit)
            except Exception:
                logger.exception("Dish search unavailable. Check scripts/setup_dish_search.py and the local Chroma index.")
                self.close()
                self.state = "unavailable"
                self.retry_at = monotonic() + 30
                return []
