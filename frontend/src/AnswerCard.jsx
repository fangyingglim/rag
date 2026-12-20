import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";   // adds tables to react-markdown

export default function AnswerCard({ question, data }) {
  const tokens = (data.input_tokens + data.output_tokens).toLocaleString();

  return (
    <section className="result">
      <h2>{question}</h2>
      <div className="answer">
        <Markdown remarkPlugins={[remarkGfm]}>{data.answer}</Markdown>
      </div>

      {data.searches.map((search, i) => <SearchNote key={i} search={search} />)}
      <SectionsRead chunks={data.chunks} />
      <p className="muted">{data.seconds} seconds, {tokens} tokens</p>
    </section>
  );
}

function SearchNote({ search }) {
  const queries = search.queries.map(query => `“${query}”`).join(", ");
  if (search.failed) {
    return (
      <p className="warning">
        Claude wanted to look up {queries}, but the search was busy. This answer may be missing something.
      </p>
    );
  }
  return <p>Claude also searched for {queries}.</p>;
}

function SectionsRead({ chunks }) {
  // one line per file: {"Meat.txt": ["Meat > Cooked Meat", ...], ...}
  const sections = {};
  for (const { file, section } of chunks) {
    if (!sections[file]) sections[file] = [];   // first chunk from this file: start its list
    if (!sections[file].includes(section)) {    // a long section is split into several chunks; show it once
      sections[file].push(section);
    }
  }
  const count = Object.values(sections).flat().length;

  return (
    <details>
      <summary>The {count} wiki sections Claude read</summary>
      <ul>
        {Object.entries(sections).map(([file, names]) => (
          <li key={file}><strong>{file}</strong>: {names.join("; ")}</li>
        ))}
      </ul>
    </details>
  );
}
