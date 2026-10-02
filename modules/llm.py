"""LLM module using Groq Cloud (OpenAI-compatible chat completions).

The model is never hardcoded - it is auto-selected from Groq's live /models
endpoint at startup (see modules/providers.py) and can be pinned with
GROQ_LLM_MODEL in .env.
"""

import os
import json
import random
import re
import asyncio
import threading
import logging
from typing import Generator, Optional

import httpx

import config
from modules.providers import groq_registry, GroqRegistry, ProviderError

logger = logging.getLogger(__name__)

# Extra completion budget granted to reasoning models so hidden chain-of-thought
# tokens cannot starve the visible answer.
REASONING_HEADROOM = 512

# Thread-safe singleton lock
_llm_lock = threading.Lock()

# Dynamic closing phrases - ChatGPT style (~70% with closing, ~30% natural ending)
CLOSING_PHRASES = [
    "",  # No closing - natural ending (30%)
    "",  # No closing
    "",  # No closing
    "Let me know if you need more details.",  # 70% with closing
    "Feel free to ask if you have follow-up questions.",
    "Let me know if you'd like me to elaborate.",
    "Happy to explain further if needed.",
    "Let me know if anything's unclear.",
    "Feel free to ask more about this.",
    "I can go deeper into any part of this.",
]


DISPLAY_FORMATS = ("text", "table", "chart", "diagram")


def _valid_diagram(diagram: object) -> bool:
    """Validate the small, renderer-safe diagram contract returned by the LLM."""
    if not isinstance(diagram, dict):
        return False
    title = diagram.get("title")
    nodes = diagram.get("nodes")
    edges = diagram.get("edges")
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        return False
    if not isinstance(nodes, list) or not (2 <= len(nodes) <= 10):
        return False
    if not isinstance(edges, list) or len(edges) > 16:
        return False

    node_ids = set()
    for node in nodes:
        if not isinstance(node, dict):
            return False
        node_id = node.get("id")
        label = node.get("label")
        group = node.get("group", "")
        if (
            not isinstance(node_id, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", node_id)
            or node_id in node_ids
            or not isinstance(label, str)
            or not label.strip()
            or len(label) > 80
            or not isinstance(group, str)
            or len(group) > 40
        ):
            return False
        node_ids.add(node_id)

    for edge in edges:
        if not isinstance(edge, dict):
            return False
        source = edge.get("from")
        target = edge.get("to")
        label = edge.get("label", "")
        if (
            source not in node_ids
            or target not in node_ids
            or not isinstance(label, str)
            or len(label) > 60
        ):
            return False
    return True


def _diagram_is_grounded(diagram: dict, context: str) -> bool:
    """Require named diagram components to appear in retrieved evidence."""
    # Visual output is deliberately a document-analysis feature. A web result
    # or an uncited general answer must not turn into an authoritative diagram.
    if not context or "--- Evidence [" not in context:
        return False
    evidence_words = set(re.findall(r"[a-z0-9]{3,}", context.lower()))
    ignored = {
        "data", "flow", "process", "system", "service", "module", "step",
        "stage", "input", "output", "user", "document", "component",
    }
    labels = [node.get("label", "") for node in diagram.get("nodes", [])]
    labels.extend(edge.get("label", "") for edge in diagram.get("edges", []))
    for label in labels:
        words = [
            word for word in re.findall(r"[a-z0-9]{3,}", label.lower())
            if word not in ignored
        ]
        if words and not any(word in evidence_words for word in words):
            return False
    return True


def parse_display_payload(raw: str) -> dict:
    """Turn model output into renderer-safe structured display data."""
    text = (raw or "").strip()
    fallback = {
        "format": "text", "text": text, "table": None, "chart": None,
        "diagram": None,
    }
    if not text:
        return fallback

    candidate = text
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate)

    try:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1:
            return fallback
        data = json.loads(candidate[start:end + 1])
    except (json.JSONDecodeError, TypeError, ValueError):
        return fallback

    if not isinstance(data, dict):
        return fallback

    fmt = data.get("format", "text")
    if fmt not in DISPLAY_FORMATS:
        fmt = "text"

    table = data.get("table") if fmt == "table" else None
    chart = data.get("chart") if fmt == "chart" else None
    diagram = data.get("diagram") if fmt == "diagram" else None

    spoken = data.get("text")
    if not isinstance(spoken, str) or not spoken.strip():
        if fmt == "chart" and isinstance(chart, dict) and chart.get("title"):
            spoken = str(chart["title"])
        elif fmt == "table":
            spoken = "Here is the comparison."
        else:
            spoken = "Here is the answer." if text.startswith("{") else text

    if fmt == "table":
        if not (
            isinstance(table, dict)
            and isinstance(table.get("headers"), list)
            and table.get("headers")
            and isinstance(table.get("rows"), list)
            and table.get("rows")
        ):
            fmt = "text"
            table = None

    if fmt == "chart":
        labels = chart.get("labels") if isinstance(chart, dict) else None
        values = chart.get("values") if isinstance(chart, dict) else None
        series = chart.get("series") if isinstance(chart, dict) else None
        chart_type = chart.get("type") if isinstance(chart, dict) else None
        if (
            not isinstance(chart, dict)
            or chart_type not in ("bar", "line", "pie")
            or not isinstance(labels, list)
            or not labels
            or not (
                (isinstance(values, list) and values)
                or (isinstance(series, list) and series)
            )
        ):
            fmt = "text"
            chart = None

    if fmt == "diagram" and not _valid_diagram(diagram):
        fmt = "text"
        diagram = None

    return {
        "format": fmt,
        "text": spoken.strip(),
        "table": table,
        "chart": chart,
        "diagram": diagram,
    }


class LLMEngine:
    """Groq-based LLM engine for chat completions."""
    
    _instance = None
    _model_id = None
    _features = None
    
    def __new__(cls):
        """Thread-safe singleton pattern."""
        if cls._instance is None:
            with _llm_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the LLM connection with a live-resolved model."""
        if LLMEngine._model_id is None:
            LLMEngine._model_id = groq_registry.pick("chat")
            # Ask the provider what this model can do rather than assuming.
            LLMEngine._features = next(
                (m["features"] for m in groq_registry.models()
                 if m["id"] == LLMEngine._model_id),
                [],
            )
            logger.info(
                "[llm] using %s (auto-resolved, features=%s)",
                LLMEngine._model_id,
                LLMEngine._features,
            )
        self.model = LLMEngine._model_id
        self.is_reasoning = "reasoning" in (LLMEngine._features or [])
        self.system_prompt = config.SYSTEM_PROMPT
        self.conversation_history = []

    # ------------------------------------------------------------------
    # Groq transport
    # ------------------------------------------------------------------
    @property
    def _headers(self) -> dict:
        key = os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            raise RuntimeError("GROQ_API_KEY is not set in .env")
        return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def _payload(self, messages: list, tokens: int = None, stream: bool = False, temperature: float = 0.7, json_mode: bool = False) -> dict:
        """Build a Groq chat-completions request body."""
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "top_p": 0.9,
            "stream": stream,
        }
        if json_mode and not stream:
            body["response_format"] = {"type": "json_object"}
        if tokens:
            # Reasoning models (gpt-oss, qwen3) spend part of the completion
            # budget on hidden chain-of-thought that never reaches the user.
            # A raw 60-token cap gets fully consumed by reasoning and returns
            # EMPTY content, so give reasoning models headroom and keep the
            # thinking short. Answer length is governed by the prompt
            # ("N sentences"), not by this ceiling.
            if self.is_reasoning:
                body["reasoning_effort"] = "low"
                body["max_completion_tokens"] = tokens + REASONING_HEADROOM
            else:
                body["max_completion_tokens"] = tokens
        return body

    def _complete(self, messages: list, tokens: int = None, temperature: float = 0.7, json_mode: bool = False) -> str:
        """Single-shot completion. Returns the assistant text only."""
        resp = httpx.post(
            f"{GroqRegistry.BASE_URL}/chat/completions",
            headers=self._headers,
            json=self._payload(messages, tokens, temperature=temperature, json_mode=json_mode),
            timeout=120,
        )
        resp.raise_for_status()
        message = resp.json()["choices"][0]["message"]
        # NOTE: reasoning models (gpt-oss) also return a "reasoning" field
        # containing private chain-of-thought. We deliberately read only
        # "content" so internal reasoning is never shown or spoken aloud.
        return message.get("content") or ""

    def _stream(self, messages: list, tokens: int = None, temperature: float = 0.7):
        """Yield assistant text deltas from a streaming completion."""
        with httpx.stream(
            "POST",
            f"{GroqRegistry.BASE_URL}/chat/completions",
            headers=self._headers,
            json=self._payload(messages, tokens, stream=True, temperature=temperature),
            timeout=120,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                data = line[6:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0]["delta"]
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                # Ignore "reasoning" deltas - content only.
                content = delta.get("content")
                if content:
                    yield content
    
    def _has_context(self, context: Optional[str]) -> bool:
        return bool(context and context.strip())

    def _build_prompt(self, message: str, context: str, sentence_count: str, closing: str, is_followup: bool = False) -> str:
        """
        Build the document-grounded prompt.
        Shared between chat() and chat_stream() for consistency.
        """
        closing_line = f'- End your answer with: "{closing}"' if closing.strip() else ''

        if is_followup:
            return f"""Reference content from uploaded documents:
{context}

Previous conversation context is available above. The user is asking a follow-up.

Current question: {message}

INSTRUCTIONS:
- Prefer the reference content when it answers the question.
- This is a follow-up - continue the same topic when the documents still apply.
- Synthesize a complete answer from the relevant parts of the reference.
- If the documents are related but incomplete, use them first and say what is missing.
- If the question is unrelated to the documents, answer from general knowledge.
- Provide a friendly, conversational answer ({sentence_count} sentences).
- Do not start with filler like "Okay", "So", or "Well".
- Do not mention document structure (chapter, figure, table, page) or filenames.
{closing_line}
"""
        return f"""Reference content from uploaded documents:
{context}

Question: {message}

INSTRUCTIONS:
- Prefer the reference content when it answers the question.
- Synthesize a complete answer. For comparisons, describe each item separately.
- If the question has multiple parts, answer all of them.
- If the documents are related but incomplete, use them first and say what is missing.
- If the question is unrelated to the documents, answer from general knowledge.
- Provide a friendly, conversational answer ({sentence_count} sentences).
- Do not start with filler like "Okay", "So", or "Well".
- Do not mention document structure (chapter, figure, table, page) or filenames.
{closing_line}
"""
    
    
    def _history_for_turn(self, history=None):
        if history is not None:
            return list(history)
        return list(self.conversation_history)

    def resolve_query(self, message: str, history=None, memory: str = "") -> dict:
        """Ask for clarification or rewrite a resolved query for retrieval."""
        working_history = self._history_for_turn(history)
        recent = working_history[-4:]
        history_text = "\n".join(
            f"{item.get('role', 'user')}: {item.get('content', '')}"
            for item in recent
        )
        prompt = f"""Decide whether the user's latest request is ambiguous.

Ask a clarification question only when there are two or more materially
different, plausible meanings that would produce different answers and the
conversation does not resolve them. Do not silently assume one meaning.
If the latest message is a short answer to a previous clarification, combine
it with that earlier request into a complete resolved query.

Earlier compacted memory:
{memory or "(none)"}

Recent conversation:
{history_text or "(none)"}

Latest user message:
{message}

Return only this JSON object:
{{
  "ambiguous": true or false,
  "clarification": "one concise question with useful options, or empty",
  "resolved_query": "complete unambiguous query to search, or the original request"
}}"""
        try:
            raw = self._complete(
                [
                    {
                        "role": "system",
                        "content": (
                            "You identify genuine ambiguity without asking "
                            "unnecessary questions."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                tokens=250,
                temperature=0.1,
                json_mode="json_mode" in (LLMEngine._features or []),
            )
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("resolver response is not an object")
            ambiguous = bool(data.get("ambiguous"))
            clarification = str(data.get("clarification") or "").strip()
            resolved = str(data.get("resolved_query") or message).strip()
            if ambiguous and not clarification:
                raise ValueError("ambiguous response has no clarification")
            return {
                "ambiguous": ambiguous,
                "clarification": clarification,
                "resolved_query": resolved or message,
            }
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning("Query ambiguity resolver fallback: %s", exc)
            return {
                "ambiguous": False,
                "clarification": "",
                "resolved_query": message,
            }

    async def resolve_query_async(
        self, message: str, history=None, memory: str = ""
    ) -> dict:
        return await asyncio.to_thread(
            self.resolve_query, message, history, memory
        )

    def chat(self, message: str, context: str = None, detailed: bool = False, return_display: bool = False, history=None, memory: str = ""):
        """
        Send a message to the LLM and get a response.
        
        Args:
            message: User message
            context: Optional RAG context to include
            detailed: If True, generate longer detailed response
            return_display: If True, return {format, text, table, chart}
            
        Returns:
            LLM response text, or a display payload when return_display is True
        """
        try:
            has_context = self._has_context(context)
            closing = random.choice(CLOSING_PHRASES)
            
            # DYNAMIC response length based on question type
            message_lower = message.lower()
            
            # Complex questions that need detailed answers
            complex_keywords = ['compare', 'difference', 'differences', 'vs', 'versus', 
                               'list', 'steps', 'stages', 'phases', 'advantages', 'disadvantages',
                               'pros and cons', 'benefits', 'features', 'characteristics',
                               'how does', 'how do', 'how is', 'process', 'explain how',
                               'describe', 'elaborate', 'in detail', 'detailed', 'example', 'examples']
            
            if detailed or any(kw in message_lower for kw in complex_keywords):
                sentence_count = config.LLM_DETAILED_SENTENCE_COUNT
                tokens = config.LLM_DETAILED_TOKENS
            else:
                sentence_count = config.LLM_DEFAULT_SENTENCE_COUNT
                tokens = config.LLM_DEFAULT_TOKENS
            
            working_history = self._history_for_turn(history)
            is_followup = any(kw in message.lower() for kw in [
                'explain', 'further', 'more', 'elaborate', 'detail', 'example', 'another'
            ]) and (len(working_history) > 0 or bool(memory))
            
            if has_context:
                user_content = self._build_prompt(message, context, sentence_count, closing, is_followup)
                system_prompt = config.RAG_SYSTEM_PROMPT
                temperature = 0.3
            else:
                user_content = message
                system_prompt = config.SYSTEM_PROMPT
                temperature = 0.7
            
            messages = [
                {"role": "system", "content": system_prompt}
            ]
            if memory and str(memory).strip():
                messages.append({
                    "role": "system",
                    "content": "Earlier in this chat (compacted memory):\n" + str(memory).strip(),
                })
            
            keep = getattr(config, "CHAT_KEEP_RECENT", 8)
            messages.extend(working_history[-keep:])
            messages.append({"role": "user", "content": user_content})
            
            use_json = "json_mode" in (LLMEngine._features or [])
            assistant_message = self._complete(
                messages, tokens, temperature=temperature, json_mode=use_json
            )
            
            payload = parse_display_payload(assistant_message)
            if payload["format"] == "diagram" and not _diagram_is_grounded(
                payload["diagram"], context if has_context else ""
            ):
                # A polished diagram can look authoritative, so do not render
                # one unless its named components are in retrieved evidence.
                payload["format"] = "text"
                payload["diagram"] = None
                payload["text"] = (
                    payload["text"].rstrip()
                    + " I could not verify every diagram component from the retrieved document evidence."
                )
            spoken = payload["text"]
            
            emoji_pattern = re.compile("["
                u"\U0001F600-\U0001F64F"  # emoticons
                u"\U0001F300-\U0001F5FF"  # symbols & pictographs
                u"\U0001F680-\U0001F6FF"  # transport & map symbols
                u"\U0001F1E0-\U0001F1FF"  # flags
                u"\U00002702-\U000027B0"
                u"\U000024C2-\U0001F251"
                "]+", flags=re.UNICODE)
            spoken = emoji_pattern.sub('', spoken).strip()
            
            if has_context:
                doc_ref_pattern = re.compile(
                    r'\b(Figure|Fig\.?|Table|Chapter|Section|Page)\s*[\d\.]+\b',
                    re.IGNORECASE
                )
                spoken = doc_ref_pattern.sub('', spoken)
            spoken = re.sub(r'\s{2,}', ' ', spoken).strip()
            payload["text"] = spoken
            
            if history is None:
                self.conversation_history.append({"role": "user", "content": message})
                self.conversation_history.append({"role": "assistant", "content": spoken})
                if len(self.conversation_history) > 6:
                    self.conversation_history = self.conversation_history[-6:]
            
            return payload if return_display else spoken
            
        except Exception as e:
            error_msg = f"I'm having trouble connecting to the language model. Error: {str(e)}"
            logger.error("LLM error: %s", e)
            if return_display:
                return {
                    "format": "text", "text": error_msg, "table": None,
                    "chart": None, "diagram": None,
                }
            return error_msg
    
    async def chat_async(self, message: str, context: str = None, detailed: bool = False, return_display: bool = False, history=None, memory: str = ""):
        """
        Async version of chat - doesn't block the event loop.
        Use this in FastAPI endpoints for better concurrency.
        """
        return await asyncio.to_thread(
            self.chat, message, context, detailed, return_display, history, memory
        )

    def summarize_memory(self, older_messages: list, existing_memory: str = "") -> str:
        """Fold older turns into a short stored memory for the same chat."""
        if not older_messages:
            return existing_memory or ""
        transcript = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')}"
            for m in older_messages
            if m.get("content")
        )
        prompt = (
            "Write a compact memory of this chat for later turns. "
            "Keep facts, names, decisions, and open questions. "
            "Plain text, at most 12 sentences.\n\n"
            f"Previous memory:\n{existing_memory or '(none)'}\n\n"
            f"Older messages to fold in:\n{transcript}"
        )
        return self._complete(
            [
                {"role": "system", "content": "You write compact conversation memories."},
                {"role": "user", "content": prompt},
            ],
            tokens=400,
            temperature=0.3,
            json_mode=False,
        ).strip()

    async def summarize_memory_async(self, older_messages: list, existing_memory: str = "") -> str:
        return await asyncio.to_thread(self.summarize_memory, older_messages, existing_memory)
    
    def chat_stream(self, message: str, context: str = None) -> Generator[str, None, None]:
        """
        Stream a response from the LLM.
        
        Args:
            message: User message
            context: Optional RAG context
            
        Yields:
            Response chunks as they arrive
        """
        try:
            has_context = self._has_context(context)
            closing = random.choice(CLOSING_PHRASES)
            
            is_followup = any(kw in message.lower() for kw in [
                'explain', 'further', 'more', 'elaborate', 'detail', 'example', 'another'
            ]) and len(self.conversation_history) > 0
            
            if has_context:
                user_content = self._build_prompt(
                    message, context, config.LLM_DETAILED_SENTENCE_COUNT, closing, is_followup
                )
                system_prompt = config.RAG_SYSTEM_PROMPT
                temperature = 0.3
            else:
                user_content = message
                system_prompt = config.SYSTEM_PROMPT
                temperature = 0.7
            
            messages = [
                {"role": "system", "content": system_prompt}
            ]
            recent_history = self.conversation_history[-12:]
            messages.extend(recent_history)
            messages.append({"role": "user", "content": user_content})
            
            full_response = ""
            stream = self._stream(messages, config.LLM_DETAILED_TOKENS, temperature=temperature)
            
            # Pattern to remove emojis
            emoji_pattern = re.compile("["
                u"\U0001F600-\U0001F64F"  # emoticons
                u"\U0001F300-\U0001F5FF"  # symbols & pictographs
                u"\U0001F680-\U0001F6FF"  # transport & map symbols
                u"\U0001F1E0-\U0001F1FF"  # flags
                u"\U00002702-\U000027B0"
                u"\U000024C2-\U0001F251"
                "]+", flags=re.UNICODE)
            
            # Pattern to remove document references
            doc_ref_pattern = re.compile(
                r'\b(Figure|Fig\.?|Table|Chapter|Section|Page)\s*[\d\.]+\b',
                re.IGNORECASE
            )
            
            for content in stream:
                content = emoji_pattern.sub('', content)
                if has_context:
                    content = doc_ref_pattern.sub('', content)
                full_response += content
                yield content
            
            # Store conversation history for follow-up questions
            self.conversation_history.append({"role": "user", "content": message})
            self.conversation_history.append({"role": "assistant", "content": full_response})
            
            # Keep history minimal for speed (last 3 exchanges = 6 messages)
            if len(self.conversation_history) > 6:
                self.conversation_history = self.conversation_history[-6:]
            
        except Exception as e:
            yield f"Error: {str(e)}"
    
    def clear_history(self):
        """Clear conversation history."""
        self.conversation_history = []
    
    def check_connection(self) -> bool:
        """Check that the Groq API is reachable and our model is live."""
        try:
            available = {m["id"] for m in groq_registry.models()}
            if self.model in available:
                return True
            logger.warning(
                "[llm] model %s is no longer offered by Groq", self.model
            )
            return False
        except ProviderError as e:
            logger.error("Groq connection check failed: %s", e)
            return False
        except Exception as e:
            logger.error("Groq connection check failed: %s", e)
            return False


# Global instance
llm_engine = None

def get_llm_engine() -> LLMEngine:
    """Get or create the LLM engine singleton."""
    global llm_engine
    if llm_engine is None:
        llm_engine = LLMEngine()
    return llm_engine
