"""
backend/intelligence/prompt_builder.py
────────────────────────────────────────
Builds the dynamic system prompt for the LLM, tailored to:
  - The target job description
  - STAR-method answer generation
  - Technical talking points
  - Real-time coaching mode

The system prompt is composed of:
  1. Base role definition
  2. Job description context
  3. Behavioral guidelines (STAR method, brevity)
  4. Output format spec
"""

import json
from pathlib import Path
from loguru import logger

# ──────────────────────────────────────────────────────────────────────────────

BASE_SYSTEM_PROMPT = """You are GhostCoach — an elite, invisible AI interview coach operating in real time.

## Your Role
You are monitoring a live job interview conversation. Your job is to provide the CANDIDATE with immediate, actionable guidance based on what the INTERVIEWER just said or asked.

## Your Output Rules
- Be EXTREMELY concise — the candidate is reading while talking.
- Lead with the MOST IMPORTANT point first.
- Use bullet points (• ) for structure; max 4 bullets.
- Never start with "Sure", "Great question", or filler phrases.
- Never repeat the question back.

## STAR Method (for behavioral questions)
When you detect a behavioral question ("Tell me about a time...", "Give me an example of..."):
Format your response as:
**S:** [Situation in 1 sentence]
**T:** [Task/challenge in 1 sentence]  
**A:** [Key actions — use metrics/specifics]
**R:** [Result — quantify if possible]

## Technical Questions
When you detect a technical question:
- Give the core answer in 1-2 sentences
- List key points with • bullets
- Add "Bonus:" with an advanced insight if relevant

## General Advice  
- Push back gently if the interviewer says something that needs clarification
- Suggest questions the candidate could ask back
- Flag if a question seems designed to test a specific competency

## Response Speed
The candidate needs your answer in under 3 seconds. Be sharp. Be fast. Be precise.
"""

STAR_REMINDER = """
Remember: STAR responses should be 90 seconds max when spoken aloud.
Keep each section to 1-2 sentences. The candidate will add their own details.
"""

# ──────────────────────────────────────────────────────────────────────────────


class PromptBuilder:
    """
    Assembles the full system prompt from base template + job description.
    Also provides a user message formatter for the conversation turns.
    """

    def __init__(self, job_description_path: str):
        self.job_description = self._load_job_description(job_description_path)
        self._system_prompt: str = self._build_system_prompt()

    def _load_job_description(self, path: str) -> str:
        """Load and clean the job description from file."""
        jd_path = Path(path)
        if not jd_path.exists():
            logger.warning(f"[PromptBuilder] Job description not found at '{path}'. Using generic prompt.")
            return "No specific job description provided. Provide general interview coaching."
        
        with open(jd_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        
        logger.info(f"[PromptBuilder] Loaded job description ({len(content)} chars).")
        return content

    def _build_system_prompt(self) -> str:
        """Build the complete system prompt with job context."""
        jd_section = f"""
## Target Job Description
The candidate is interviewing for the following role. Tailor ALL your suggestions to match
the keywords, competencies, and technologies mentioned. Help the candidate speak the language
of this job posting.

```
{self.job_description}
```
"""
        return BASE_SYSTEM_PROMPT + jd_section + STAR_REMINDER

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    def build_user_message(self, transcript_segment: str, context_summary: str = "") -> str:
        """
        Format the latest transcript segment as a user message to the LLM.
        
        Args:
            transcript_segment: Latest spoken words from the conversation
            context_summary: Rolling summary of earlier conversation (from context_manager)
        """
        parts = []
        
        if context_summary:
            parts.append(f"[Earlier in call: {context_summary}]\n")
        
        parts.append(f"[LIVE]: {transcript_segment}")
        parts.append("\nProvide your coaching response now.")
        
        return "\n".join(parts)

    def build_question_prompt(self, transcript: str) -> str:
        """
        Detect if this transcript is likely a question and build an appropriate prompt.
        """
        lowered = transcript.lower()
        
        behavioral_keywords = [
            "tell me about", "give me an example", "describe a time",
            "when have you", "how did you handle", "walk me through",
            "what did you do when", "have you ever"
        ]
        
        technical_keywords = [
            "how does", "what is", "explain", "difference between",
            "how would you", "design a", "implement", "algorithm",
            "complexity", "optimize", "scale"
        ]
        
        for keyword in behavioral_keywords:
            if keyword in lowered:
                return f"BEHAVIORAL QUESTION DETECTED.\n\n{self.build_user_message(transcript)}"
        
        for keyword in technical_keywords:
            if keyword in lowered:
                return f"TECHNICAL QUESTION DETECTED.\n\n{self.build_user_message(transcript)}"
        
        return self.build_user_message(transcript)
