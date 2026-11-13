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
    "antigravity": {"label": "Google Antigravity", "cli": "gemini", "color": "#F59E0B", "models": ALL_MODELS,
                    "plans": {"Free": [60000, 24], "Pro": [500000, 24]},
                    "strengths": ["devops", "testing", "docs"]},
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
    "antigravity": ["default", "gemini-2.5-pro", "gemini-2.5-flash"],
    "custom": ["default"],
}


def stages_for(project):
    return SDLC if project.get("lifecycle", "sdlc") == "sdlc" else ADLC
