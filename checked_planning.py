"""Check short, explicit worker/dependency questions, with no task execution."""
import re

_NAMES = r"[a-z][a-z0-9_-]{0,15}"
_JOB = re.compile(
    rf"(?:job )?(?P<name>{_NAMES}) "
    rf"(?:(?:needs|requires|depends on) (?:job )?(?P<parent>{_NAMES}) and |is independent and )?"
    r"takes (?P<minutes>[1-9][0-9]{0,4}) (?:minutes?|mins?)")
_COUNTS = "one two three four five six seven".split()
_CAPACITY = re.compile(r"([1-7]|" + "|".join(_COUNTS) + r") workers? can run jobs (?:concurrently|in parallel)")


def _parse(question):
    if type(question) is not str or len(question)>1200 or not question.isascii():
        return None
    sentences = re.split(r"[.;] +", " ".join(question.lower().split()))
    if not 3 <= len(sentences) <= 9 or sentences[-1] not in (
            "earliest finish?", "earliest finish time?", "what is the earliest finish time?"):
        return None
    cap = _CAPACITY.fullmatch(sentences[-2])
    if not cap:
        return None
    workers = int(cap[1]) if cap[1].isdigit() else _COUNTS.index(cap[1]) + 1
    jobs = {}
    for line in sentences[:-2]:
        m = _JOB.fullmatch(line)
        if not m or m["name"] in jobs:
            return None
        jobs[m["name"]] = (int(m["minutes"]), m["parent"])
    return workers, jobs


def _solve(workers, jobs):
    # Enumerate feasible chronological start orders. For each next job,
    # taking the first free identical worker at the earliest legal instant
    # cannot delay a later start in that order. Idle time is permitted.
    best, best_finish = None, sum(duration for duration, _ in jobs.values()) + 1
    plan = {}
    free = [0]*workers

    def visit(previous):
        nonlocal best, best_finish
        if len(plan) == len(jobs):
            best_finish, best = max(free), dict(plan)
            return
        slot = free.index(min(free))
        available = free[slot]
        for name, (length, parent) in jobs.items():
            if name in plan or parent and parent not in plan:
                continue
            start = max(previous, available, plan[parent][2] if parent else 0)
            end = start + length
            if end >= best_finish:
                continue
            plan[name] = (slot, start, end)
            free[slot] = end
            visit(start)
            free[slot] = available
            del plan[name]
    visit(0)
    return best


def _valid(plan, workers, jobs):
    if not plan or jobs.keys() != plan.keys():
        return False
    busy = [[] for _ in range(workers)]
    for name, (slot, start, end) in plan.items():
        duration, parent = jobs[name]
        if not 0 <= slot < workers or start < 0 or end-start != duration:
            return False
        if parent and (parent not in plan or plan[parent][2] > start):
            return False
        if any(a < end and b > start for a,b in busy[slot]):
            return False
        busy[slot].append((start,end))
    return True


def calculate(question):
    parsed = _parse(question)
    if not parsed:
        return None
    workers, jobs = parsed
    if any(parent and parent not in jobs for _,parent in jobs.values()):
        return "A prerequisite is missing. Include every job and its duration."
    plan = _solve(workers,jobs)
    if plan is None:
        return "The dependencies form a cycle. There is no feasible finish time."
    if not _valid(plan, workers, jobs):
        raise ValueError("Could not verify the job order. Check the dependencies.")
    finish = max(end for _,_,end in plan.values())
    rows = [f"Earliest finish is {finish} minutes.", ""]
    for name, (slot, start, end) in plan.items():
        parent = jobs[name][1]
        reason = f" after {parent.upper()} finishes" if parent else ""
        rows.append(f"- Worker {slot+1} runs {name.upper()} from minute {start} to {end}{reason}.")
    overlap = next(((a,b) for a,(_,s,t) in plan.items() for b,(_,u,v) in plan.items()
                    if a != b and u < t and s < v), None)
    if overlap:
        rows.append(f"\n{overlap[0].upper()} and {overlap[1].upper()} run in parallel.")
    return "\n".join(rows)
