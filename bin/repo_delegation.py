"""Instructions shared by Studio, Work, and explicit workflow turns."""

def guidance(role, stream, *, herdr):
    examples = (
        "Split research questions, audience analysis or checks of the brief. Keep synthesis and shared handoff edits with the Studio lead."
        if role == "studio" else
        "Split investigation, independent components or test design. During handoff preparation use read-only help and wait for implementation approval."
    )
    if herdr and stream:
        mechanism = (
            f"Use `{role} flow helper {stream} --from-lead --kind research --scope '<specific question and deliverable>'` "
            "for each independent assignment. Launch these short commands in sequence, then keep working while the children run in parallel. "
            "Read hc --skill once for waiting and reading reports by the returned helper name. "
            "Use --kind code only for authorized edits in a clean, isolated helper worktree. "
            "If isolation is unavailable, keep the edits with the lead and delegate read-only work. "
            "Collect the report and verify and integrate any changes before retiring your own finished child. For a completed research helper use hc kill HELPER; hc rm HELPER with the same returned name, after collecting its result. Remove its isolated worktree only once its work is safely integrated; preserve unresolved changes."
        )
    else:
        mechanism = (
            "Use the current provider’s native child-agent tools when available under the approved subscription. "
            "Assign disjoint files to writers; if isolation or file ownership is unclear, use read-only children. "
            "Collect their reports and release your own finished children. If a provider requires separate permission for child agents, respect it. If delegation is unavailable, continue locally."
        )
    return f"""PARALLEL WORK
For an actual user task, use scoped child agents by default wherever independent work can proceed usefully in parallel. No separate permission is needed unless the user or repository restricts delegation. Handle small or tightly dependent tasks yourself; do not launch helpers for startup, idle time or an ordinary resume.
{examples}
Give each child one distinct outcome, relevant context, allowed files and a check or evidence to return. Reuse active work; do not duplicate effort or let children spawn more agents. Keep other work moving yourself while children work. Respect the same role, permissions and account limits. Do not enable paid APIs, switch providers on failure or add Claude helpers automatically.
{mechanism}
The lead owns decisions, integration and testing. Check the actual diffs and evidence, handle unresolved questions, and finish or account for every assignment before handoff. Helper reports never replace the independent review."""
