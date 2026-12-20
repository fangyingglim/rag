import { useState } from "react";

const EXAMPLES = ["Which boss shows up in each season?", "How do I make a Thermal Stone?", "What can Wigfrid eat?"];

export default function QuestionForm({ onAsk, waiting }) {
  const [text, setText] = useState("");

  function submit(event) {
    event.preventDefault();   // stay on this page instead of reloading it
    const question = text.trim();
    if (question && !waiting) onAsk(question);
  }

  return (
    <>
      <form onSubmit={submit}>
        <input
          aria-label="Your question"
          placeholder="How much health does Deerclops have?"
          maxLength={500}
          value={text}
          onChange={event => setText(event.target.value)}
        />
        {/* off while waiting: every question costs money */}
        <button disabled={waiting}>Ask</button>
      </form>

      {/* an example only fills the box, so a stray click doesn't spend anything */}
      <div className="examples">
        {EXAMPLES.map(example => (
          <button key={example} type="button" onClick={() => setText(example)}>{example}</button>
        ))}
      </div>
    </>
  );
}
