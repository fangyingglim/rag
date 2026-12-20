import { useEffect, useState } from "react";
import { askApi } from "./api.js";
import QuestionForm from "./QuestionForm.jsx";
import AnswerCard from "./AnswerCard.jsx";

export default function App() {
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);   // {question, data} once there is an answer

  async function ask(question) {
    setWaiting(true);
    setError("");
    setResult(null);
    try {
      const data = await askApi(question);
      setResult({ question, data });
    } catch (e) {
      setError(e.message);
    } finally {
      setWaiting(false);
    }
  }

  return (
    <main>
      <h1>Ask the Don't Starve Together wiki</h1>
      <p className="muted">
        Answers come only from a set of saved wiki pages. Each question is answered on its own, so include the full
        question every time.
      </p>

      <QuestionForm onAsk={ask} waiting={waiting} />
      <div role="status">
        {waiting && <WaitingTimer />}
        {error && <p className="warning">{error}</p>}
      </div>
      {result && <AnswerCard question={result.question} data={result.data} />}
    </main>
  );
}

function WaitingTimer() {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => setSeconds(s => s + 1), 1000); // 1. runs when the component appears
    return () => clearInterval(timer);  // 2. handed to React now, run when the component disappears
  }, []);

  return <p className="muted">Reading the wiki… {seconds}s (usually 5 to 15 seconds)</p>;
}
