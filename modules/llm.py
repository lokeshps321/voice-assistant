"""LLM module using Ollama."""

import random
import re
import asyncio
import threading
import ollama
from typing import Generator, Optional
import config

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


class LLMEngine:
    """Ollama-based LLM engine for chat completions."""
    
    _instance = None
    
    def __new__(cls):
        """Thread-safe singleton pattern."""
        if cls._instance is None:
            with _llm_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the LLM connection."""
        self.model = config.OLLAMA_MODEL
        self.system_prompt = config.SYSTEM_PROMPT
        self.conversation_history = []
    
    def _build_prompt(self, message: str, context: str, sentence_count: str, closing: str, is_followup: bool = False) -> str:
        """
        Build the enhanced prompt for the LLM.
        Shared between chat() and chat_stream() for consistency.
        """
        if is_followup:
            return f"""Reference content from uploaded syllabus:
{context}

Previous conversation context is available above. The student is asking a follow-up question about the topic we were just discussing.

Current question: {message}

CRITICAL INSTRUCTIONS:
- You MUST answer ONLY using the information provided in the reference content above.
- This is a follow-up question - continue explaining the same topic from the previous conversation.
- SYNTHESIZE: Combine all relevant details from the reference content into a single, cohesive explanation.
- EXAMPLES: If the follow-up asks for an 'example', 'instance', or 'scenario', you MUST find a SPECIFIC real-world case, company name, project, or concrete situation mentioned in the reference content. Quote it directly. Do NOT give abstract descriptions - find the actual example in the text. If the content mentions "for example..." or "such as..." - USE THOSE.
- HELPFUL FALLBACK: If the question cannot be answered perfectly, but there is RELATED information in the reference content, explain that related information clearly and mention that the specific detail is missing.
- DO NOT use any knowledge from your training data or general knowledge.
- Provide a friendly, conversational answer ({sentence_count} sentences) like a helpful teacher continuing to explain to students.
- NO FILLER WORDS: Do not start your response with "Okay", "So", "Well", or "Okay so then". Start directly with the information.
- DO NOT use emojis, symbols, or special characters.
- If NO related information exists at all in the context, respond: "Sorry, that's not in the syllabus!"
- NEVER mention document examples like \"Chapter\", \"Figure\", \"Table\", \"Page numbers\", or filenames (\"chap01\", \"F1\", \"file1\"). Explain in your own words.
- End your answer with: "{closing}"
- Write as if you're having a friendly conversation with a student.
"""
        else:
            return f"""Reference content from uploaded syllabus:
{context}

Question: {message}

CRITICAL INSTRUCTIONS:
- You MUST answer ONLY using the information provided in the reference content above.
- SYNTHESIZE: Research all parts of the provided context and combine them into a complete, comprehensive answer. 
- COMPARISONS: If asked to compare, contrast, or find differences between two things, you MUST describe EACH item's features SEPARATELY and CLEARLY. Do NOT mix or swap attributes between them.
- MULTI-PART: If the question has multiple parts (e.g., "What is X? What are advantages and disadvantages?"), you MUST answer ALL parts. For advantages/disadvantages questions, clearly label and LIST them separately (e.g., "Advantages: ... Disadvantages: ...").
- HELPFUL FALLBACK: If the question cannot be answered perfectly, but there is RELATED information in the reference content, explain that related information clearly and mention that the specific detail is missing.
- DO NOT use any knowledge from your training data or general knowledge.
- Provide a friendly, conversational answer ({sentence_count} sentences) like a helpful teacher explaining to students.
- NO FILLER WORDS: Do not start your response with "Okay", "So", "Well", or "Okay so then". Start directly with the information.
- DO NOT use emojis, symbols, or special characters.
- If NO related information exists at all in the context, respond: "Sorry, that's not in the syllabus!"
- ABSOLUTELY NEVER mention: "Figure", "Table", "Chapter", "Page", "Section", or any document references like "chap01", "F1", "file1", "2.3". Explain concepts in YOUR OWN WORDS only.
- EXAMPLES: If the question asks for an 'example', you MUST find and QUOTE a specific real-world scenario or use-case mentioned in the reference content (e.g., 'accounting software mandated by government regulations'). Do NOT just describe phases or steps - find the actual example mentioned in the text.
- End your answer with: "{closing}"
- Write as if you're having a friendly conversation with a student.
"""
    
    
    def chat(self, message: str, context: str = None, detailed: bool = False) -> str:
        """
        Send a message to the LLM and get a response.
        
        Args:
            message: User message
            context: Optional RAG context to include
            detailed: If True, generate longer detailed response
            
        Returns:
            LLM response text
        """
        try:
            # STRICT: If no context, refuse to answer
            if not context or context.strip() == "":
                return "Sorry, that information is not in the uploaded documents. Please ask something related to the syllabus!"
            
            # Pick a random closing phrase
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
            
            # Check if this is a follow-up question
            is_followup = any(kw in message.lower() for kw in [
                'explain', 'further', 'more', 'elaborate', 'detail', 'example', 'another'
            ]) and len(self.conversation_history) > 0
            
            # Build the prompt using shared helper
            enhanced_message = self._build_prompt(message, context, sentence_count, closing, is_followup)
            
            # Build messages list
            messages = [
                {"role": "system", "content": self.system_prompt}
            ]
            
            # Add conversation history (minimal for speed)
            recent_history = self.conversation_history[-6:]
            messages.extend(recent_history)
            
            # Add current message
            messages.append({"role": "user", "content": enhanced_message})
            
            # Call Ollama with STRICT settings for factual responses
            response = ollama.chat(
                model=self.model,
                messages=messages,
                options={
                    "num_predict": tokens,  # Adjust based on detail level
                    "temperature": 0.3,  # LOW temperature = more factual, less creative/hallucination
                    "top_k": 10,          # Narrower focus for accuracy
                }
            )
            
            assistant_message = response['message']['content']
            
            # Remove any emojis that might have been added
            emoji_pattern = re.compile("["
                u"\U0001F600-\U0001F64F"  # emoticons
                u"\U0001F300-\U0001F5FF"  # symbols & pictographs
                u"\U0001F680-\U0001F6FF"  # transport & map symbols
                u"\U0001F1E0-\U0001F1FF"  # flags
                u"\U00002702-\U000027B0"
                u"\U000024C2-\U0001F251"
                "]+", flags=re.UNICODE)
            assistant_message = emoji_pattern.sub('', assistant_message).strip()
            
            # Remove any Figure/Table/Chapter references the LLM might have included
            doc_ref_pattern = re.compile(
                r'\b(Figure|Fig\.?|Table|Chapter|Section|Page)\s*[\d\.]+\b',
                re.IGNORECASE
            )
            assistant_message = doc_ref_pattern.sub('', assistant_message)
            # Clean up any double spaces left behind
            assistant_message = re.sub(r'\s{2,}', ' ', assistant_message).strip()
            
            # Store conversation history for follow-up questions
            self.conversation_history.append({"role": "user", "content": message})
            self.conversation_history.append({"role": "assistant", "content": assistant_message})
            
            # Keep history minimal for speed (last 3 exchanges = 6 messages)
            if len(self.conversation_history) > 6:
                self.conversation_history = self.conversation_history[-6:]
            
            return assistant_message
            
        except Exception as e:
            error_msg = f"I'm having trouble connecting to the language model. Error: {str(e)}"
            print(f"LLM error: {e}")
            return error_msg
    
    async def chat_async(self, message: str, context: str = None, detailed: bool = False) -> str:
        """
        Async version of chat - doesn't block the event loop.
        Use this in FastAPI endpoints for better concurrency.
        
        Args:
            message: User message
            context: Optional RAG context to include
            detailed: If True, generate longer detailed response
            
        Returns:
            LLM response text
        """
        # Run the sync chat in a thread pool to avoid blocking
        return await asyncio.to_thread(self.chat, message, context, detailed)
    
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
            # STRICT: If no context, refuse to answer
            if not context or context.strip() == "":
                yield "Sorry, that information is not in the uploaded documents. Please ask something related to the syllabus!"
                return
            
            # Pick a random closing phrase
            closing = random.choice(CLOSING_PHRASES)
            
            # Check if this is a follow-up question
            is_followup = any(kw in message.lower() for kw in [
                'explain', 'further', 'more', 'elaborate', 'detail', 'example', 'another'
            ]) and len(self.conversation_history) > 0
            
            # Build the prompt - STRICT DOCUMENT-ONLY approach with human-like tone
            if is_followup:
                enhanced_message = f"""Reference content from uploaded syllabus:
{context}

Previous conversation context is available above. The student is asking a follow-up question about the topic we were just discussing.

Current question: {message}

CRITICAL INSTRUCTIONS:
- You MUST answer ONLY using the information provided in the reference content above
- This is a follow-up question - continue explaining the same topic from the previous conversation
- EXAMPLES: If the follow-up asks for an 'example', 'instance', or 'scenario', you MUST find a SPECIFIC real-world case, company name, project, or concrete situation mentioned in the reference content. Quote it directly. Do NOT give abstract descriptions.
- DO NOT use any knowledge from your training data or general knowledge
- Provide a friendly, conversational answer (3-5 sentences) like a helpful teacher continuing to explain to students
- NO FILLER WORDS: Do not start your response with "Okay", "So", "Well", or "Okay so then". Start directly with the information.
- Write naturally and conversationally - avoid robotic or overly formal language
- DO NOT use emojis, symbols, or special characters in your response
- If the question CANNOT be answered from the reference content, you MUST respond with: "Sorry, that's not in the syllabus!"
- DO NOT make assumptions or infer information not explicitly stated in the documents
- NEVER mention Figure numbers (like Figure 2.4), Table numbers, Page numbers, Chapter numbers, or any document structure references - just explain the concept
- End your answer with: "{closing}"
- Write as if you're having a friendly conversation with a student"""
            else:
                enhanced_message = f"""Reference content from uploaded syllabus:
{context}

Question: {message}

CRITICAL INSTRUCTIONS:
- You MUST answer ONLY using the information provided in the reference content above
- DO NOT use any knowledge from your training data or general knowledge
- Provide a friendly, conversational answer (3-5 sentences) like a helpful teacher explaining to students
- NO FILLER WORDS: Do not start your response with "Okay", "So", "Well", or "Okay so then". Start directly with the information.
- Write naturally and conversationally - avoid robotic or overly formal language
- DO NOT use emojis, symbols, or special characters in your response
- If the question CANNOT be answered from the reference content, you MUST respond with: "Sorry, that's not in the syllabus!"
- DO NOT make assumptions or infer information not explicitly stated in the documents
- NEVER mention Figure numbers (like Figure 2.4), Table numbers, Page numbers, Chapter numbers, or any document structure references - just explain the concept
- EXAMPLES: If the question asks for an 'example', you MUST find and QUOTE a specific real-world scenario or use-case mentioned in the reference content (e.g., 'accounting software mandated by government regulations'). Do NOT just describe phases or steps - find the actual example mentioned in the text.
- End your answer with: "{closing}"
- Write as if you're having a friendly conversation with a student"""
            
            # Build messages list
            messages = [
                {"role": "system", "content": self.system_prompt}
            ]
            # Add conversation history (last 12 messages for better context)
            recent_history = self.conversation_history[-12:]
            messages.extend(recent_history)
            messages.append({"role": "user", "content": enhanced_message})
            
            # Stream response
            full_response = ""
            stream = ollama.chat(
                model=self.model,
                messages=messages,
                stream=True
            )
            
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
            
            for chunk in stream:
                if 'message' in chunk and 'content' in chunk['message']:
                    content = chunk['message']['content']
                    # Remove emojis from each chunk
                    content = emoji_pattern.sub('', content)
                    # Remove document references from each chunk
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
        """Check if Ollama is running and model is available."""
        try:
            models = ollama.list()
            # Get full model names (including :version) and base names
            model_list = models.get('models', [])
            for m in model_list:
                full_name = m.get('model', m.get('name', ''))
                base_name = full_name.split(':')[0]
                # Check both full name match and base name match
                if full_name == self.model or base_name == self.model.split(':')[0]:
                    return True
            return False
        except Exception as e:
            print(f"Ollama connection check failed: {e}")
            return False


# Global instance
llm_engine = None

def get_llm_engine() -> LLMEngine:
    """Get or create the LLM engine singleton."""
    global llm_engine
    if llm_engine is None:
        llm_engine = LLMEngine()
    return llm_engine
