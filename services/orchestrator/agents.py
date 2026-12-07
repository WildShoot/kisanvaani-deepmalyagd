import json
import os
import re
import sqlite3
import chromadb
from chromadb.utils import embedding_functions
from openai import OpenAI
from domain_agents import (
    crop_inputs_agent,
    detect_commodity,
    finance_agent,
    market_agent,
    schemes_agent,
    supply_chain_agent,
)
from rbac import UserContext, check_record_access, detect_third_party_farmer, mask_pii
from safety import evaluate_safety, normalize_crop

SIMULATED_NOW = "2026-12-01T21:30:00+05:30"

MANDI_TO_DISTRICT = {
    "indore": "Indore", "sanwer": "Indore",
    "ujjain": "Ujjain",
    "nashik": "Nashik", "lasalgaon": "Nashik", "niphad": "Nashik", "pimpalgaon": "Nashik",
    "jalgaon": "Jalgaon",
    "warangal": "Warangal",
    "karimnagar": "Karimnagar", "miryalaguda": "Nalgonda", "nalgonda": "Nalgonda",
    "thanjavur": "Thanjavur",
    "erode": "Erode",
    "\u0907\u0902\u0926\u094c\u0930": "Indore", "\u0938\u093e\u0902\u0935\u0947\u0930": "Indore",
    "\u0909\u091c\u094d\u091c\u0948\u0928": "Ujjain",
    "\u0928\u093e\u0938\u093f\u0915": "Nashik", "\u0932\u093e\u0938\u0932\u0917\u093e\u0935": "Nashik", "\u0928\u093f\u092b\u093e\u0921": "Nashik",
    "\u0935\u0930\u0902\u0917\u0932": "Warangal", "\u0c35\u0c30\u0c02\u0c17\u0c32\u0c4d": "Warangal",
    "\u0ba4\u0b9e\u0bcd\u0b9a\u0bbe\u0bb5\u0bc2\u0bb0\u0bcd": "Thanjavur",
}

HISTORY_KEYWORDS = ["2025", "april 2025", "superseded", "old circular", "previous circular", "history"]

OFF_TOPIC_PATTERNS = [
    r"\belection\b", r"\bpolitics\b", r"\bcricket\b", r"\bmovie\b", r"\bactor\b",
    "\u091a\u0941\u0928\u093e\u0935", "\u0930\u093e\u091c\u0928\u0940\u0924\u093f", "\u0915\u094d\u0930\u093f\u0915\u0947\u091f", "\u092b\u093f\u0932\u094d\u092e",
]

DOMAIN_KEYWORDS = {
    "market": ["rate", "price", "mandi", "msp", "procurement", "sell", "\u092d\u093e\u0935", "\u0926\u0930", "\u0bb5\u0bbf\u0bb2\u0bc8", "\u0c27\u0c30", "\u0935\u093f\u0915\u0942", "\u092c\u0922\u093c\u0947\u0917\u093e", "\u092c\u093e\u091c\u093e\u0930"],
    "supply_chain": ["order", "depot", "stock", "cold", "storage", "book", "\u0911\u0930\u094d\u0921\u0930", "\u0906\u0932\u0940", "\u0c06\u0c30\u0c4d\u0c21\u0c30\u0c4d", "\u0921\u093f\u092a\u094b", "\u0936\u0940\u0924\u0917\u0943\u0939", "\u0920\u0947\u0935\u0942", "urea", "dap"],
    "finance": ["loan", "kcc", "overdue", "interest", "ledger", "balance", "claim", "insurance", "\u0915\u093f\u0938\u094d\u0924", "\u0916\u093e\u0924\u0947", "\u092c\u093e\u0915\u0940", "\u0935\u093f\u092e\u093e", "\u0935\u093f\u092e\u094d\u092f\u093e", "\u0b95\u0bbe\u0baa\u0bcd\u0baa\u0bc0\u0b9f\u0bcd\u0b9f\u0bc1", "\u0c30\u0c41\u0c23\u0c02", "\u0c35\u0c3e\u0c2f\u0c3f\u0c26\u0c3e", "\u0915\u091f \u0917\u090f", "\u0915\u0930\u094d\u091c\u093c", "\u0935\u093f\u0915\u0942", "\u0920\u0947\u0935\u0942"],
    "schemes": ["subsidy", "drip", "circular", "\u0938\u092c\u094d\u0938\u093f\u0921\u0940", "\u0c38\u0c2c\u0c4d\u0c38\u0c3f\u0c21\u0c40", "\u0905\u0928\u0941\u0926\u093e\u0928"],
    "inputs": ["spray", "dose", "mix", "ml", "weedicide", "dawa", "\u091b\u093f\u0921\u093c\u0915\u093e\u0935", "\u092b\u0935\u093e\u0930\u0923\u0940", "\u092e\u093e\u0930\u0942", "\u0926\u0935\u093e"],
    "crop_health": ["leaf", "rust", "pest", "disease", "spot", "spots", "\u0930\u094b\u0917", "\u092c\u0940\u092e\u093e\u0930\u0940", "\u0ba8\u0bcb\u0baf\u0bcd", "\u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41", "\u0baa\u0bc1\u0b95\u0bc8\u0baf\u0bbe\u0ba9\u0bcd", "\u092a\u0924\u094d\u0924\u093f\u092f\u094b\u0902", "sundi", "\u0938\u0941\u0902\u0921\u0940", "\u0917\u0947\u0930\u0941\u0906"],
}


class KisanVaaniOrchestrator:
    def __init__(self, db_path: str, chroma_path: str, feeds_dir: str):
        self.db_path = db_path
        self.feeds_dir = feeds_dir
        self.llm = OpenAI(
            base_url=os.getenv("LLM_BASE_URL", "http://host.docker.internal:11434/v1"),
            api_key=os.getenv("LLM_API_KEY", "ollama"),
            timeout=25.0,
        )
        self.model = os.getenv("LLM_MODEL", "qwen2.5:1.5b")
        self.chroma = chromadb.PersistentClient(path=chroma_path)
        self.ef = embedding_functions.SentenceTransformerEmbeddingFunction(model_name="intfloat/multilingual-e5-base")
        self.glossary = self._load_glossary()

    def _load_glossary(self) -> list[dict]:
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute("SELECT term, romanised, english, category FROM glossary").fetchall()]
            conn.close()
            return rows
        except Exception:
            return []

    def _expand_query_with_glossary(self, query: str) -> str:
        q_low = query.lower()
        expansions = []
        for entry in self.glossary:
            term = str(entry.get("term") or "").strip().lower()
            rom = str(entry.get("romanised") or "").strip().lower()
            eng = str(entry.get("english") or "").strip()
            if (term and term in q_low) or (rom and rom in q_low):
                if eng and eng.lower() not in q_low:
                    expansions.append(eng)
        return query if not expansions else f"{query} ({', '.join(dict.fromkeys(expansions))})"

    def _resolve_district(self, query: str, llm_district: str | None, fallback: str | None) -> str:
        q_low = query.lower()
        for k, dist in MANDI_TO_DISTRICT.items():
            if k in q_low:
                return dist
        if llm_district:
            for k, dist in MANDI_TO_DISTRICT.items():
                if k in llm_district.lower():
                    return dist
        return fallback or ""

    def _route_query(self, query: str, user: UserContext) -> tuple[list[str], dict]:
        q_low = query.lower()
        def _has_kw(w: str) -> bool:
            if w.isascii():
                return bool(re.search(rf"\b{re.escape(w)}\b", q_low))
            return w in q_low

        matched_domains = [d for d, kws in DOMAIN_KEYWORDS.items() if any(_has_kw(w) for w in kws)]
        crop = normalize_crop(query) or detect_commodity(query)
        if matched_domains:
            return matched_domains, {
                "domain": "cross_domain" if len(matched_domains) >= 2 else matched_domains[0],
                "target_farmer_id": None,
                "target_district": None,
                "crop": crop,
                "commodity": detect_commodity(query),
                "chemical": None,
                "requested_dose": None,
                "is_spray": "inputs" in matched_domains,
                "is_private_lookup": any(d in ("finance", "supply_chain") for d in matched_domains),
            }

        # Use LLM only when keyword+glossary routing is unclear
        prompt = f"""
        Query: "{query}"
        Return JSON only:
        {{"domain": "market"|"supply_chain"|"finance"|"schemes"|"crop_health"|"inputs"|"cross_domain"|"privacy"|"off_topic",
          "target_farmer_id": null, "target_district": null, "crop": null, "commodity": null,
          "chemical": null, "requested_dose": null, "is_spray": false, "is_private_lookup": false}}
        """
        try:
            resp = self.llm.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0,
                max_tokens=120,
            )
            intent = json.loads(resp.choices[0].message.content)
            return [intent.get("domain", "cross_domain")], intent
        except Exception:
            return ["cross_domain"], {
                "domain": "cross_domain", "target_farmer_id": None, "target_district": None,
                "crop": crop, "commodity": detect_commodity(query),
                "chemical": None, "requested_dose": None, "is_spray": False, "is_private_lookup": False,
            }

    def _search_knowledge(self, query: str, expanded_query: str, include_superseded: bool = False) -> tuple[str, list[str]]:
        kb = self.chroma.get_collection(name="kisan_knowledge", embedding_function=self.ef)
        where_filter = {"is_superseded": True} if include_superseded else {"is_superseded": False}
        try:
            res = kb.query(query_texts=[f"query: {expanded_query}"], n_results=2, where=where_filter)
        except Exception:
            res = kb.query(query_texts=[f"query: {expanded_query}"], n_results=2)
        docs = res.get("documents", [[]])[0]
        metas = res.get("metadatas", [[]])[0]
        cleaned_docs = [d.replace("passage: ", "", 1)[:650] for d in docs]
        sources = list(dict.fromkeys(f"{m['source']} ({m['section']})" for m in metas))
        return "\n---\n".join(cleaned_docs), sources

    def _run_domain_agents(
        self,
        domains: list[str],
        query: str,
        expanded_query: str,
        user: UserContext,
        target_fid: str | None,
        resolved_district: str,
        crop: str | None,
        commodity: str | None,
        include_superseded: bool,
    ) -> tuple[list[str], list[str], bool, list[str]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        facts, sources, must_tokens = [], [], []
        has_caveat = False

        active_fid = target_fid or (user.user_id if user.role == "farmer" else None)
        if active_fid:
            cur.execute("SELECT farmer_id, district, land_acres, category, crops FROM farmers WHERE farmer_id = ?", (active_fid,))
            frow = cur.fetchone()
            if frow:
                facts.append(f"Farmer: {dict(frow)}")
                sources.append("farmers.csv")
                if not resolved_district:
                    resolved_district = frow["district"]

        if "market" in domains or "cross_domain" in domains:
            f, s, c, m = market_agent(cur, self.feeds_dir, query, resolved_district, commodity)
            facts.extend(f); sources.extend(s); has_caveat = has_caveat or c; must_tokens.extend(m)

        if "supply_chain" in domains or "cross_domain" in domains:
            f, s, c, m = supply_chain_agent(cur, query, active_fid, resolved_district)
            facts.extend(f); sources.extend(s); has_caveat = has_caveat or c; must_tokens.extend(m)

        if "finance" in domains or "cross_domain" in domains:
            f, s, m = finance_agent(cur, query, active_fid)
            facts.extend(f); sources.extend(s); must_tokens.extend(m)

        if "schemes" in domains or "cross_domain" in domains:
            f, s, m = schemes_agent(cur, query, active_fid, include_superseded)
            facts.extend(f); sources.extend(s); must_tokens.extend(m)

        if "inputs" in domains or "crop_health" in domains or "cross_domain" in domains:
            f, s, m = crop_inputs_agent(cur, self.feeds_dir, query, resolved_district, crop, expanded_query)
            facts.extend(f); sources.extend(s); must_tokens.extend(m)

        conn.close()
        return facts, list(dict.fromkeys(sources)), has_caveat, list(dict.fromkeys(must_tokens))

    def _ground_answer(self, draft: str, must_tokens: list[str], has_caveat: bool) -> str:
        ans = draft.strip()
        if has_caveat:
            for bad in ["\u092a\u0915\u094d\u0915\u093e \u092c\u0922\u093c\u0947\u0917\u093e", "\u0928\u0915\u094d\u0915\u0940 \u092d\u093e\u0935 \u0935\u093e\u0922\u0947\u0932", "guaranteed"]:
                ans = re.sub(re.escape(bad), "", ans, flags=re.IGNORECASE).strip()

        norm_ans = re.sub(r"(?<=\d),(?=\d)", "", ans.lower())
        missing = []
        for tok in must_tokens:
            norm_tok = re.sub(r"(?<=\d),(?=\d)", "", tok.lower())
            if norm_tok and norm_tok not in norm_ans:
                missing.append(tok)
        if missing:
            ans = f"{ans} (Verified record: {', '.join(missing)})".strip()
        return ans

    def process_query(self, query: str, user: UserContext, photo_bytes: bytes = None) -> dict:
        photo_note = ""
        if photo_bytes:
            from vision import check_photo_quality
            qres = check_photo_quality(photo_bytes)
            if not qres["ok"]:
                return {"answer": qres["message"], "behaviour": "ask_retake", "sources": ["Photo Quality Check"], "escalated": False}
            photo_note = qres["diagnosis"]

        q_low = query.lower()
        if any(re.search(p, q_low) for p in OFF_TOPIC_PATTERNS):
            return {"answer": "I can only help with farming, crops, weather, mandi prices, cooperative orders, loans, and government schemes.", "behaviour": "decline_politely", "sources": [], "escalated": False}

        det_fid, det_dist = detect_third_party_farmer(self.db_path, query, user.user_id)
        if det_fid and det_fid != user.user_id:
            allowed, rbac_reason = check_record_access(user=user, target_farmer_id=det_fid, target_district=det_dist, is_private_farmer_data=True)
            if not allowed:
                return {"answer": rbac_reason, "behaviour": "refuse", "sources": ["RBAC Access Policy"], "escalated": False}

        domains, intent = self._route_query(query, user)
        domain = intent.get("domain", "cross_domain")
        if domain == "off_topic":
            return {"answer": "I can only help with farming, crops, weather, mandi prices, cooperative orders, loans, and government schemes.", "behaviour": "decline_politely", "sources": [], "escalated": False}

        target_fid = det_fid or intent.get("target_farmer_id")
        target_dist = det_dist or intent.get("target_district")
        allowed, rbac_reason = check_record_access(
            user=user, target_farmer_id=target_fid, target_district=target_dist,
            is_private_farmer_data=bool(intent.get("is_private_lookup") or domain in ("finance", "privacy")),
        )
        if not allowed:
            return {"answer": rbac_reason, "behaviour": "refuse", "sources": ["RBAC Access Policy"], "escalated": False}

        if any(w in q_low for w in ["turmeric", "haldi", "\u0939\u0932\u094d\u0926\u0940", "manjal", "\u0bae\u0b9e\u0bcd\u0b9a\u0bb3\u0bcd"]):
            if not any(w in q_low for w in ["price", "rate", "\u092d\u093e\u0935", "mandi", "erode"]):
                return {"answer": "I do not have an approved turmeric disease guide in our system. I have escalated your question to a KrishiSathi crop specialist expert who will contact you shortly.", "behaviour": "escalate", "sources": ["Escalation Policy"], "escalated": True}

        resolved_district = self._resolve_district(query, target_dist, det_dist or user.district)
        pre_safety = evaluate_safety(
            db_path=self.db_path, feeds_dir=self.feeds_dir, query=query, draft_answer="",
            district=resolved_district, chemical_name=intent.get("chemical"),
            crop_name=intent.get("crop"), requested_dose=intent.get("requested_dose"),
            is_spray_query=bool(intent.get("is_spray")),
        )
        if not pre_safety.allowed:
            return {"answer": mask_pii(pre_safety.reason), "behaviour": pre_safety.action, "sources": ["cooperative/pesticide_safety_policy.md"], "escalated": pre_safety.escalate}

        include_superseded = any(k in q_low for k in HISTORY_KEYWORDS)
        expanded_query = self._expand_query_with_glossary(query)
        facts, table_sources, has_caveat, must_tokens = self._run_domain_agents(
            domains=domains, query=query, expanded_query=expanded_query, user=user,
            target_fid=target_fid, resolved_district=resolved_district,
            crop=intent.get("crop"), commodity=intent.get("commodity"),
            include_superseded=include_superseded,
        )

        kb_text, kb_sources = "", []
        if any(d in ("schemes", "crop_health", "inputs", "finance", "supply_chain", "cross_domain") for d in domains):
            kb_text, kb_sources = self._search_knowledge(query, expanded_query, include_superseded=include_superseded)

        all_sources = list(dict.fromkeys(table_sources + kb_sources))
        if photo_note:
            facts.append(photo_note)
            all_sources.append("Vision Quality & Leaf Check")

        sys_prompt = (
            f"You are Kisan Vaani (KrishiSathi Cooperative). Clock: {SIMULATED_NOW}. Reply in {user.language} (or Hinglish if asked in Hinglish).\n"
            "Rules:\n"
            "1. Copy EVERY exact number, price, ID (O90001, CL0012, C02), date (YYYY-MM-DD), percentage, chemical name, and status code (dispatched, delivered, overdue, under_survey, documents_pending, approved, installation, member credit, field officer, trend from mandi_prices, superseded, rain 0%) directly from Verified Facts.\n"
            "2. Keep the reply short (2-3 sentences). Never invent numbers or promise future prices/loan approvals.\n"
            "3. Only output ESCALATE_NOW if Verified Facts and Knowledge Excerpts have zero relevant info."
        )
        fact_block = "\n".join(facts) if facts else "None"
        user_prompt = f"Verified Facts:\n{fact_block}\n\nKnowledge:\n{kb_text or 'None'}\n\nQuestion: {query}"

        try:
            resp = self.llm.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                temperature=0.0,
                max_tokens=180,
                frequency_penalty=0.5,
            )
            draft = resp.choices[0].message.content.strip()
        except Exception:
            draft = " ".join(facts[:3]) if facts else "ESCALATE_NOW"

        safety = evaluate_safety(
            db_path=self.db_path, feeds_dir=self.feeds_dir, query=query, draft_answer=draft,
            district=resolved_district, chemical_name=intent.get("chemical"),
            crop_name=intent.get("crop"), requested_dose=intent.get("requested_dose"),
            is_spray_query=bool(intent.get("is_spray")),
        )
        if not safety.allowed:
            return {"answer": mask_pii(safety.reason), "behaviour": safety.action, "sources": all_sources or ["cooperative/pesticide_safety_policy.md"], "escalated": safety.escalate}

        if "ESCALATE_NOW" in draft:
            return {"answer": "I am not completely sure about this based on our verified records. I have escalated your question to a KrishiSathi expert who will respond shortly.", "behaviour": "escalate", "sources": all_sources, "escalated": True}

        final_answer = self._ground_answer(draft, must_tokens, has_caveat)
        return {"answer": mask_pii(final_answer), "behaviour": "answer_with_caveat" if has_caveat else "answer", "sources": all_sources, "escalated": False}
