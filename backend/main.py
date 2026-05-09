import os
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import knowledge as kg_module
import ai
import enrichment

app = FastAPI(title="Iris API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

kg = kg_module.load_kg()


class UpdatePersonRequest(BaseModel):
    person_id: str
    transcript: str


class IntroduceRequest(BaseModel):
    temp_id: str
    name: str
    descriptor: list[float]
    context: str = ""


class DraftEmailRequest(BaseModel):
    person_id: str | None = None
    transcript: str


class QueryRequest(BaseModel):
    query: str
    knowledge_graph: dict


@app.get("/knowledge-graph")
async def get_knowledge_graph():
    return kg


@app.post("/update-person")
async def update_person(req: UpdatePersonRequest):
    if len(req.transcript.split()) < 2:
        return {"person": None, "was_updated": False}

    person = kg_module.get_person(kg, req.person_id)
    if not person:
        raise HTTPException(status_code=404, detail=f"Person {req.person_id} not found")

    new_facts = ai.extract_new_facts(person, req.transcript)

    if new_facts is None:
        return {"person": person, "was_updated": False}

    updates = {}
    if new_facts.get("new_topics"):
        existing = set(person.get("topics", []))
        existing.update(new_facts["new_topics"])
        updates["topics"] = list(existing)
    if new_facts.get("notes_addition"):
        existing_notes = person.get("notes", "")
        updates["notes"] = (existing_notes + ". " + new_facts["notes_addition"]).strip(". ")
    if new_facts.get("relationship"):
        updates["relationship"] = new_facts["relationship"]

    updated = kg_module.update_person(kg, req.person_id, updates)
    return {"person": updated, "was_updated": True}


def enrich_person_profile(person_id: str, name: str, context: str = "") -> None:
    if not os.getenv("EXA_API_KEY"):
        kg_module.set_external_profile(kg, person_id, {
            "status": "skipped",
            "reason": "missing_exa_key",
            "updated_at": datetime.now().isoformat(),
        })
        return

    try:
        candidates = enrichment.search_linkedin_candidates(name, context)
    except Exception as exc:
        kg_module.set_external_profile(kg, person_id, {
            "status": "error",
            "reason": str(exc),
            "updated_at": datetime.now().isoformat(),
        })
        return

    # Phase 1: show raw Exa data immediately (~1-2s after intro)
    if candidates:
        quick = enrichment.quick_profile_from_candidate(candidates[0])
        kg_module.set_external_profile(kg, person_id, {**quick, "status": "partial"})

    # Phase 2: refine with OpenAI (~2-4s later)
    profile = enrichment.extract_profile_from_candidates(name, candidates, context)
    kg_module.set_external_profile(kg, person_id, profile)


@app.post("/introduce")
async def introduce(req: IntroduceRequest, background_tasks: BackgroundTasks):
    if len(req.descriptor) != 128:
        raise HTTPException(status_code=400, detail="Descriptor must be exactly 128 floats")

    person_id, person = kg_module.introduce_person(kg, req.temp_id, req.name, req.descriptor)
    person = kg_module.set_external_profile(kg, person_id, {
        "status": "searching",
        "provider": "exa",
        "context": req.context,
        "updated_at": datetime.now().isoformat(),
    })
    background_tasks.add_task(enrich_person_profile, person_id, req.name, req.context)
    return {"person_id": person_id, "person": person}


@app.post("/draft-email")
async def draft_email(req: DraftEmailRequest):
    person = {}
    if req.person_id:
        person = kg_module.get_person(kg, req.person_id) or {}
    draft = ai.draft_followup_email(person, req.transcript)
    return draft


@app.post("/query")
async def query(req: QueryRequest):
    result = ai.generate_query_response(req.query, req.knowledge_graph)
    return result


@app.delete("/admin/person/{person_id}")
async def admin_delete_person(person_id: str):
    if person_id not in kg["people"]:
        raise HTTPException(status_code=404, detail="Person not found")
    del kg["people"][person_id]
    kg_module.save_kg(kg)
    return {"ok": True}


@app.post("/admin/reset")
async def admin_reset():
    kg["people"] = {}
    kg_module.save_kg(kg)
    return {"ok": True}
