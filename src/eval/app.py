import json
from pathlib import Path
import streamlit as st
import pandas as pd

RESULTS_DIR = Path("results/retrieval")

st.title("Retrieval eval")

# pick a run folder, newest first
run_names = sorted([folder.name for folder in RESULTS_DIR.iterdir() if folder.is_dir()], reverse=True)
run_name = st.selectbox("Run", run_names)

run = json.loads((RESULTS_DIR / run_name / "results.json").read_text(encoding="utf-8"))
summary = run["summary"]
results = run["results"]

# headline numbers side by side
col1, col2, col3 = st.columns(3)
col1.metric("Evidence hit@1", f"{summary['evidence_hit_at']['1']:.0%}")
col2.metric("Evidence coverage@5", f"{summary['evidence_coverage_at']['5']:.0%}")
col3.metric("File hit@1", f"{summary['file_hit_at']['1']:.0%}")


st.subheader("Metrics by k")
ks = ["1", "3", "5", "10"]   # k = how many top chunks we look at
metrics = pd.DataFrame(
    {
        "File hit": [summary["file_hit_at"][k] for k in ks],
        "Evidence hit": [summary["evidence_hit_at"][k] for k in ks],
        "Evidence coverage": [summary["evidence_coverage_at"][k] for k in ks],
    },
    index=pd.Index([int(k) for k in ks], name="k"),
)
st.dataframe(metrics.style.format("{:.0%}"))
st.line_chart(metrics)


st.subheader("Questions")
rows = []
for result in results:
    score = result["score"]
    rows.append({
        "id": result["id"],
        "type": result["type"],
        "question": result["question"],
        "has evidence": bool(result["evidence"]),
        "file rank": score["file_first_hit_rank"],
        "evidence rank": score["evidence_first_hit_rank"],
        "coverage@5": score["evidence_recall_at"].get("5"),
        "coverage@10": score["evidence_recall_at"].get("10"),
        "best distance": result["retrieved"][0]["distance"],
    })
questions_df = pd.DataFrame(rows)

if st.checkbox("Only questions whose #1 chunk missed the answer"):
    has_evidence = questions_df["has evidence"]
    missed_at_rank_1 = questions_df["evidence rank"] != 1
    questions_df = questions_df[has_evidence & missed_at_rank_1]

st.dataframe(questions_df, hide_index=True)


st.subheader("Inspect a question")

result_by_id = {result["id"]: result for result in results}   # e.g. result_by_id["F3"]
selected_id = st.selectbox("Question", list(result_by_id.keys()))
selected = result_by_id[selected_id]

st.write(f"**{selected['question']}**")
# an entry is a file name or a list of either-of files
expected = [" or ".join(g) if isinstance(g, list) else g for g in selected["expected_files"]]
st.caption(f"Expected files: {', '.join(expected) or 'none (decline)'}")

# each fact: found or not, and at which rank
chunk_texts = [chunk["text"] for chunk in selected["retrieved"]]
for fact_phrases in selected["evidence"]:
    found_rank = None
    for rank, chunk_text in enumerate(chunk_texts, start=1):
        if any(phrase in chunk_text for phrase in fact_phrases):
            found_rank = rank
            break
    status = f"✅ rank {found_rank}" if found_rank else "❌ not in top 10"
    st.write(f"{status} — `{' or '.join(fact_phrases)}`")

# the 10 retrieved chunks, click to open
all_phrases = [phrase for fact_phrases in selected["evidence"] for phrase in fact_phrases]
for chunk in selected["retrieved"]:
    has_answer = any(phrase in chunk["text"] for phrase in all_phrases)
    label = f"#{chunk['rank']}  {chunk['distance']:.3f}  {chunk['section']}  ({chunk['file']})"
    if has_answer:
        label = "✅ " + label
    with st.expander(label):
        st.text(chunk["text"])