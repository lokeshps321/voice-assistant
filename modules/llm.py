"""LLM module using Ollama."""

import random
import re
import ollama
from typing import Generator, Optional
import config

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
        """Singleton pattern."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the LLM connection."""
        self.model = config.OLLAMA_MODEL
        self.system_prompt = config.SYSTEM_PROMPT
        self.conversation_history = []
    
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
                               'describe', 'elaborate', 'in detail', 'detailed']
            
            if detailed or any(kw in message_lower for kw in complex_keywords):
                sentence_count = "5-8"
                tokens = 250
            else:
                sentence_count = "2-4"
                tokens = 120
            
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
- DO NOT use any knowledge from your training data or general knowledge
- If the question CAN be answered from the reference content, provide a friendly, conversational answer ({sentence_count} sentences) like a helpful teacher continuing to explain to students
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
- If the question CAN be answered from the reference content, provide a friendly, conversational answer ({sentence_count} sentences) like a helpful teacher explaining to students
- Write naturally and conversationally - avoid robotic or overly formal language
- DO NOT use emojis, symbols, or special characters in your response
- If the question CANNOT be answered from the reference content, you MUST respond with: "Sorry, that's not in the syllabus!"
- DO NOT make assumptions or infer information not explicitly stated in the documents
- NEVER mention Figure numbers (like Figure 2.4), Table numbers, Page numbers, Chapter numbers, or any document structure references - just explain the concept
- End your answer with: "{closing}"
- Write as if you're having a friendly conversation with a student"""
            
            # Build messages list
            messages = [
                {"role": "system", "content": self.system_prompt}
            ]
            
            # Add conversation history (last 12 messages for better context)
            # This helps with follow-up questions
            recent_history = self.conversation_history[-12:]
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
            
            # Conversation history disabled - each question is independent
            # self.conversation_history.append({"role": "user", "content": message})
            # self.conversation_history.append({"role": "assistant", "content": assistant_message})
            
            return assistant_message
            
        except Exception as e:
            error_msg = f"I'm having trouble connecting to the language model. Error: {str(e)}"
            print(f"LLM error: {e}")
            return error_msg
    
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
- DO NOT use any knowledge from your training data or general knowledge
- If the question CAN be answered from the reference content, provide a friendly, conversational answer (3-5 sentences) like a helpful teacher continuing to explain to students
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
- If the question CAN be answered from the reference content, provide a friendly, conversational answer (3-5 sentences) like a helpful teacher explaining to students
- Write naturally and conversationally - avoid robotic or overly formal language
- DO NOT use emojis, symbols, or special characters in your response
- If the question CANNOT be answered from the reference content, you MUST respond with: "Sorry, that's not in the syllabus!"
- DO NOT make assumptions or infer information not explicitly stated in the documents
- NEVER mention Figure numbers (like Figure 2.4), Table numbers, Page numbers, Chapter numbers, or any document structure references - just explain the concept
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
            
            for chunk in stream:
                if 'message' in chunk and 'content' in chunk['message']:
                    content = chunk['message']['content']
                    # Remove emojis from each chunk
                    content = emoji_pattern.sub('', content)
                    full_response += content
                    yield content
            
            # Conversation history disabled - each question is independent
            # self.conversation_history.append({"role": "user", "content": message})
            # self.conversation_history.append({"role": "assistant", "content": full_response})
            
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
