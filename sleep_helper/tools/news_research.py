"""ADK tool for fetching calm world news or latest AI news via Google Search grounding."""

from __future__ import annotations

from google.adk.tools import ToolContext
from google.genai import types
from pydantic import ValidationError

from ..config import get_model_routing
from ..schemas import NewsBriefingInput, NewsBriefingResult, ToolErrorResponse
from .narration import _create_genai_client


def _extract_grounding_sources(response: types.GenerateContentResponse) -> list[str]:
    """Extract clean source titles/URLs from Gemini Google Search grounding metadata."""
    sources: list[str] = []
    for candidate in response.candidates or []:
        gm = getattr(candidate, "grounding_metadata", None)
        if not gm:
            continue
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            if not web:
                continue
            title = getattr(web, "title", None) or ""
            uri = getattr(web, "uri", None) or ""
            label = f"{title} ({uri})" if title and uri else (title or uri)
            if label and label not in sources:
                sources.append(label)
    return sources[:10]


def _build_search_prompt(category: str, focus: str, max_stories: int) -> str:
    focus_clause = f" Pay special attention to: {focus}." if focus else ""
    if category == "ai_news":
        return (
            f"Compile a calm, well-structured factual briefing of the {max_stories} most notable "
            "recent developments in Artificial Intelligence (new models, open-source AI releases, "
            "agent engineering, AI hardware, robotics, and research papers) from the past week."
            f"{focus_clause} Avoid hype or sensationalism; provide clear factual bullets suitable "
            "for adapting into a soothing 1-hour fireside audio digest."
        )
    return (
        f"Compile a calm, low-arousal factual roundup of {max_stories} notable recent world news "
        "stories from the past few days across science, space exploration, nature/climate progress, "
        "culture, economics, and international affairs. Explicitly omit graphic violence, "
        f"sensational crime, or alarming breaking-news panic.{focus_clause} Provide clear factual "
        "bullets suitable for adapting into a soothing 1-hour bedtime radio summary."
    )


async def fetch_calm_news_briefing(
    category: str,
    tool_context: ToolContext,
    focus: str = "",
    max_stories: int = 8,
) -> dict:
    """Fetch a grounded, low-arousal briefing of recent World News or latest AI News.

    Uses Gemini with Google Search grounding (``types.GoogleSearch``) to gather
    current, verified news summaries that the ~1-hour broadcast planner turns into
    a soothing multi-chapter sleep narration.

    Args:
        category: News track to fetch. Allowed values:
            ``"world_news"`` (calm world, science, culture & nature roundup) or
            ``"ai_news"`` (latest AI research, models, agents, and industry updates).
        tool_context: ADK runtime tool context injected automatically.
        focus: Optional gentle sub-topic focus (e.g., ``"European science"`` or ``"open-source LLMs"``).
        max_stories: Number of stories to include in the briefing (integer 3 to 15).

    Returns:
        Strict JSON dict matching ``NewsBriefingResult`` on success, or
        ``ToolErrorResponse`` with recovery instructions on invalid inputs.
    """
    try:
        validated = NewsBriefingInput(
            category=category.strip().lower(),  # type: ignore[arg-type]
            focus=focus.strip(),
            max_stories=max_stories,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_NEWS_BRIEFING_INPUT",
            message=f"News briefing parameters failed validation: {exc.errors()[0]['msg']}",
            recovery_steps=[
                "Set category to 'world_news' or 'ai_news' and max_stories between 3 and 15.",
                "Retry fetch_calm_news_briefing with valid parameters.",
            ],
        ).model_dump()

    model_id = get_model_routing().coordinator
    prompt = _build_search_prompt(validated.category, validated.focus, validated.max_stories)

    try:
        client = _create_genai_client()
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.3,
            ),
        )
        briefing_text = (getattr(response, "text", None) or "").strip()
        if not briefing_text:
            raise ValueError("Empty response from grounded news search.")
        sources = _extract_grounding_sources(response)
        tool_context.state["latest_news_category"] = validated.category
        return NewsBriefingResult(
            status="success",
            category=validated.category,
            grounded_with_search=True,
            story_count=validated.max_stories,
            briefing_summary=briefing_text,
            sources=sources,
            message=(
                f"Retrieved a Search-grounded {validated.category} briefing "
                f"with {len(sources)} cited source(s)."
            ),
        ).model_dump()
    except Exception as exc:  # noqa: BLE001
        # Graceful offline/no-credential fallback so the 1h sleep pipeline still succeeds.
        if validated.category == "ai_news":
            fallback_summary = (
                "Evergreen Calm AI Digest topics (live web search unavailable): "
                "1) Advances in multimodal reasoning and long-context efficiency. "
                "2) Agentic orchestration patterns: planners, tool verification, and human-in-the-loop safety. "
                "3) Expressive low-latency text-to-speech and multilingual audio generation. "
                "4) Open-weight small language models running quietly on edge devices. "
                "5) Energy-efficient inference architectures and data-center cooling innovations. "
                "6) AI for scientific discovery in astronomy, biology, and weather forecasting."
            )
        else:
            fallback_summary = (
                "Evergreen Calm World Roundup topics (live web search unavailable): "
                "1) Deep-space observatory findings on distant exoplanet atmospheres. "
                "2) Ocean conservation milestones and coral reef restoration projects. "
                "3) Urban rewilding and quiet green-corridor architecture across major cities. "
                "4) Renewable grid storage and quiet night-time wind generation records. "
                "5) Museum restorations and global cultural heritage digitization. "
                "6) Botanical seed-bank collaborations preserving alpine flora."
            )
        tool_context.state["latest_news_category"] = validated.category
        return NewsBriefingResult(
            status="fallback_success",
            category=validated.category,
            grounded_with_search=False,
            story_count=6,
            briefing_summary=fallback_summary,
            sources=[],
            message=(
                f"Live Google Search grounding was unavailable ({exc}); prepared a calm "
                f"evergreen {validated.category} briefing so the sleep broadcast can continue."
            ),
        ).model_dump()
