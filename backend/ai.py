import json
import os
import re

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
MODEL = "gpt-4o-mini"


def _chat(prompt: str, json_mode: bool = True) -> str:
    kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        **kwargs,
    )
    return response.choices[0].message.content


def extract_new_facts(person: dict, transcript: str) -> dict | None:
    prompt = f"""You are updating a personal knowledge base about someone.

Current knowledge about this person:
- Name: {person['display_name']}
- Relationship to user: {person.get('relationship') or 'unknown'}
- Known topics: {', '.join(person['topics']) if person['topics'] else 'none'}
- Notes: {person['notes'] or 'none'}

They just said: "{transcript}"

Extract any NEW facts worth remembering. Also check if they mention their relationship to the user (e.g. "I'm your brother", "we're colleagues", "I'm your manager"). Only extract relationship if explicitly stated.
If nothing new was said, return {{"result": null}}.

Return ONLY valid JSON in this format:
{{
  "result": {{
    "new_topics": ["topic1", "topic2"],
    "notes_addition": "one sentence of new info",
    "relationship": "brother"
  }}
}}

Omit any field that has no new value. relationship should be a short lowercase word or phrase (e.g. "brother", "close friend", "colleague", "manager")."""
    try:
        data = json.loads(_chat(prompt))
        result = data.get("result")
        return result if result else None
    except (json.JSONDecodeError, KeyError):
        return None


def extract_linkedin_profile(name: str, candidates: list[dict], context: str = "") -> dict | None:
    prompt = f"""You are enriching a personal memory app after someone introduced themselves as "{name}".

Additional context from what they said:
{context or "none"}

You are given candidate public LinkedIn search results from Exa. Pick the best available profile for this name and context, even if the evidence is weak. Names often collide, so preserve a low confidence value when uncertain.
Name match is more important than context match. Do not let school, company, or location context override a clearly different surname or full name.

Candidate results:
{json.dumps(candidates, indent=2)}

Return ONLY valid JSON:
{{
  "match_found": true,
  "confidence": "high",
  "linkedin_url": "https://www.linkedin.com/in/example",
  "headline": "short professional headline",
  "role": "current role or empty string",
  "company": "current company or empty string",
  "location": "location or empty string",
  "summary": "one short sentence useful in a face-recognition infobox",
  "talk_suggestions": [
    "Ask about their current work or studies",
    "Ask about a project, skill, school, company, or event from the candidate data",
    "Ask how they know the user"
  ]
}}

If there are no usable LinkedIn profile candidates, return:
{{"match_found": false, "confidence": "low"}}

Rules:
- Use only the candidate data.
- Prefer candidates matching the additional context, such as school, company, role, location, event, or project, only after considering name similarity.
- Do not guess missing fields.
- talk_suggestions must be 2-4 concise bullets, each under 12 words, grounded in candidate data when possible.
- Use "high" only when the name and profile title clearly align.
- Use "medium" when the name aligns but details are sparse.
- Use "low" when you are unsure, but still return the best candidate when a LinkedIn URL is present."""
    try:
        data = json.loads(_chat(prompt))
    except (json.JSONDecodeError, KeyError):
        return None

    if not data.get("match_found"):
        return None

    allowed = {
        "confidence",
        "linkedin_url",
        "headline",
        "role",
        "company",
        "location",
        "summary",
        "talk_suggestions",
    }
    return {key: data.get(key, "") for key in allowed}


def generate_query_response(query: str, knowledge_graph: dict) -> dict:
    kg_summary = json.dumps(knowledge_graph, indent=2)

    prompt = f"""You are a personal AI assistant with access to the user's knowledge graph.

Knowledge graph:
{kg_summary}

User asked: "{query}"

Respond helpfully and concisely.

Return ONLY valid JSON:
{{
  "answer": "your natural language answer"
}}"""
    try:
        return json.loads(_chat(prompt))
    except (json.JSONDecodeError, KeyError):
        return {"answer": "Could not parse response."}


def draft_followup_email(person: dict, transcript: str) -> dict:
    display_name = person.get("display_name", "there")
    topics = person.get("topics", [])
    notes = person.get("notes", "")
    profile = person.get("external_profile") or {}
    role = profile.get("role", "")
    company = profile.get("company", "")
    headline = profile.get("headline", "")

    context_parts = []
    if role and company:
        context_parts.append(f"Role: {role} at {company}")
    elif headline:
        context_parts.append(f"Profile: {headline}")
    if topics:
        context_parts.append(f"Topics discussed: {', '.join(topics)}")
    if notes:
        context_parts.append(f"Notes: {notes}")
    context = "\n".join(context_parts) if context_parts else "No additional context."

    prompt = f"""Draft a short, warm, professional follow-up email to {display_name} after meeting them.

Person info:
{context}

Conversation transcript:
{transcript}

Guidelines:
- Subject line: concise and specific, reference something from the conversation
- Open with "Hi {display_name}," on its own line
- Body: 3-4 sentences, warm but professional tone
- Reference one specific thing discussed in the transcript
- End with a clear next step or open invitation to connect
- Do NOT use clichés like "It was great to meet you" as the opening sentence
- Close with "Best,\\nHan Sheng" on its own line

Return ONLY valid JSON:
{{
  "subject": "email subject here",
  "body": "Hi {display_name},\\n\\n<body paragraphs>\\n\\nBest,\\nHan Sheng"
}}"""

    text = _chat(prompt, json_mode=False)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    return {
        "subject": f"Following up — great meeting you",
        "body": f"Hi {display_name},\n\nI enjoyed our conversation. Would love to stay in touch.\n\nBest,\nHan Sheng",
    }
