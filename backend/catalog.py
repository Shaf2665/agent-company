MODELS = {
    "claude-opus-5-5": {"provider": "anthropic", "label": "Claude Opus 5.5", "tier": "heavy", "hint": "Deep reasoning for architecture and reviews"},
    "claude-sonnet-5-5": {"provider": "anthropic", "label": "Claude Sonnet 5.5", "tier": "balanced", "hint": "Great everyday coding model"},
    "gpt-6-luna": {"provider": "openai", "label": "GPT 6 Luna", "tier": "fast", "hint": "Fast and cheap for simple tasks"},
}

ALL_MODELS = list(MODELS.keys())

# plans: name -> (token limit per window, window hours). Vendors don't publish exact numbers; editable estimates.
VENDORS = {
    "claude_code": {"label": "Claude Code", "cli": "claude", "color": "#D97757", "models": ["claude-opus-5-5", "claude-sonnet-5-5"],
                    "plans": {"Free": [30000, 5], "Pro": [200000, 5], "Max": [900000, 5]},
                    "strengths": ["architecture", "review", "refactoring", "planning"]},
    "codex": {"label": "OpenAI Codex", "cli": "codex", "color": "#10B981", "models": ["gpt-6-luna", "claude-sonnet-5-5"],
              "plans": {"Free": [40000, 24], "Plus": [300000, 5], "Pro": [1000000, 5]},
              "strengths": ["implementation", "testing", "scripts"]},
    "cursor": {"label": "Cursor", "cli": "cursor-agent", "color": "#3B82F6", "models": ALL_MODELS,
               "plans": {"Free": [50000, 24], "Pro": [400000, 24]},
               "strengths": ["frontend", "implementation"]},
    "antigravity": {"label": "Google Antigravity", "cli": "agy", "color": "#F59E0B", "models": ALL_MODELS,
                    "plans": {"Free": [60000, 24], "Pro": [500000, 24]},  # token estimates for built-in/connector runs; CLI agents read agy's /usage
                    "strengths": ["devops", "testing", "docs"]},
    # Copilot bills premium requests per month, not tokens: plans are [requests, hours].
    "copilot": {"label": "GitHub Copilot CLI", "cli": "copilot", "color": "#6E40C9", "models": ALL_MODELS,
                "plans": {"Free": [50, 720], "Pro": [300, 720], "Pro+": [1500, 720]}, "quota_unit": "requests",
                "strengths": ["implementation", "review"]},
    "hermes": {"label": "Hermes Agent", "cli": "hermes", "color": "#E879F9", "models": ALL_MODELS,
               "plans": {"Free": [50000, 24], "Self-hosted": [2000000, 24]}, "strengths": ["research", "automation", "memory"]},
    "openclaw": {"label": "OpenClaw", "cli": "openclaw", "color": "#F43F5E", "models": ALL_MODELS,
                 "plans": {"Free": [50000, 24], "Self-hosted": [2000000, 24]}, "strengths": ["automation", "devops", "integrations"]},
    "opencode": {"label": "OpenCode", "cli": "opencode", "color": "#22D3EE", "models": ALL_MODELS,
                 "plans": {"Free": [50000, 24], "BYO key": [1000000, 24]}, "strengths": ["implementation", "refactoring"]},
    "aider": {"label": "Aider", "cli": "aider", "color": "#84CC16", "models": ALL_MODELS,
              "plans": {"BYO key": [1000000, 24]}, "strengths": ["implementation", "git"]},
    "api": {"label": "API Agent (custom provider)", "cli": None, "color": "#A78BFA", "models": ALL_MODELS,
            "plans": {"Free tier": [100000, 24], "Pay as you go": [2000000, 24]}, "strengths": []},
    "custom": {"label": "Custom Agent", "cli": None, "color": "#8B5CF6", "models": ALL_MODELS,
               "plans": {"Custom": [100000, 24]}, "strengths": []},
}

ROLES = {
    "pm": {"label": "Project Manager", "reports_to": "owner", "duty": "Turns ideas into requirements, plans work, breaks it into tasks and reports progress to the owner."},
    "architect": {"label": "Architect", "reports_to": "pm", "duty": "Designs the system: components, data model, APIs and technology choices."},
    "developer": {"label": "Developer", "reports_to": "pm", "duty": "Writes production code for assigned tasks, with clear file-by-file changes."},
    "tester": {"label": "QA Tester", "reports_to": "pm", "duty": "Writes test plans and test cases, finds bugs and verifies fixes."},
    "reviewer": {"label": "Code Reviewer", "reports_to": "architect", "duty": "Reviews teammates' work for correctness, security and quality; approves or requests changes."},
    "devops": {"label": "DevOps Engineer", "reports_to": "pm", "duty": "Owns CI/CD, deployment, infrastructure and monitoring."},
}

REVIEWED_ROLES = {"developer", "architect", "devops"}

SDLC = [
    {"key": "requirements", "name": "Requirements", "role": "pm", "explain": "Your PM writes down what you want: who it's for, key features and what 'done' means."},
    {"key": "planning", "name": "Planning", "role": "pm", "explain": "The team agrees on scope, milestones and risks."},
    {"key": "architecture", "name": "Architecture", "role": "architect", "explain": "The architect designs how the software is structured."},
    {"key": "tasking", "name": "Task Breakdown", "role": "pm", "explain": "Work is split into small, assignable tasks."},
    {"key": "development", "name": "Development", "role": "developer", "explain": "Developers write the code. Every change is peer-reviewed."},
    {"key": "testing", "name": "Testing", "role": "tester", "explain": "QA checks everything works and reports bugs."},
    {"key": "review", "name": "Code Review", "role": "reviewer", "explain": "A final quality and security review before release."},
    {"key": "deployment", "name": "Deployment", "role": "devops", "explain": "DevOps ships it to production. You approve the release."},
    {"key": "monitoring", "name": "Monitoring", "role": "devops", "explain": "The team sets up alerts and watches health after launch."},
    {"key": "maintenance", "name": "Maintenance", "role": "developer", "explain": "Bug fixes, upgrades and small improvements."},
]

ADLC = [
    {"key": "goals", "name": "Agent Goals", "role": "pm", "explain": "Define what the AI agent should achieve and for whom."},
    {"key": "capabilities", "name": "Capability Design", "role": "architect", "explain": "Decide the tools, memory and model the agent needs."},
    {"key": "build", "name": "Prompt & Tool Build", "role": "developer", "explain": "Write prompts, tools and integrations."},
    {"key": "evaluation", "name": "Evaluation", "role": "tester", "explain": "Score the agent against test scenarios."},
    {"key": "safety", "name": "Safety Review", "role": "reviewer", "explain": "Red-team for failures, misuse and data leaks."},
    {"key": "deployment", "name": "Deployment", "role": "devops", "explain": "Release the agent. You approve the launch."},
    {"key": "monitoring", "name": "Monitoring", "role": "devops", "explain": "Track quality, cost and drift in production."},
    {"key": "improvement", "name": "Continuous Improvement", "role": "pm", "explain": "Feed learnings back into the next version."},
]

CLI_DEFAULT_MODELS = {
    "claude_code": ["default", "opus", "sonnet", "haiku"],
    "codex": ["default", "gpt-5.5", "gpt-5.4"],
    "cursor": ["default", "auto"],
    "antigravity": ["default"],  # the live list comes from `agy models`; Gemini model names change too often to hard-code
    "copilot": ["default", "auto"],
    "hermes": ["default"],
    "openclaw": ["default"],
    "opencode": ["default", "anthropic/claude-sonnet-4-5", "openai/gpt-5"],
    "aider": ["default", "sonnet", "gpt-5"],
    "api": ["default"],
    "custom": ["default"],
}

PROVIDER_PRESETS = {
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "note": "Hundreds of models, many free (:free suffix)"},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "note": "Very fast, generous free tier"},
    "gemini": {"label": "Google AI Studio", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "note": "Free tier Gemini models"},
    "mistral": {"label": "Mistral", "base_url": "https://api.mistral.ai/v1", "note": "Free experimental tier"},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "note": "Low-cost coding models"},
    "together": {"label": "Together AI", "base_url": "https://api.together.xyz/v1", "note": "Open models"},
    "openai": {"label": "OpenAI (own key)", "base_url": "https://api.openai.com/v1", "note": "Your own OpenAI account"},
    "ollama": {"label": "Ollama (local)", "base_url": "http://localhost:11434/v1", "note": "Must be reachable from the server"},
    "custom": {"label": "Custom OpenAI-compatible", "base_url": "", "note": "Any /chat/completions endpoint"},
}

RESOURCE_KINDS = ["memory", "skill", "plugin", "mcp", "personal"]  # personal = facts about the owner, for the CEO only


def stages_for(project):
    return SDLC if project.get("lifecycle", "sdlc") == "sdlc" else ADLC
