// Sends a question to POST /ask. Returns the answer, or throws an error with a message to show on the page.
export async function askApi(question) {
  let response;
  try {
    response = await fetch("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
  } catch {
    throw new Error("Can't reach the API. Check that it is running.");
  }

  const data = await response.json().catch(() => ({}));   // a crash on the server doesn't send JSON
  if (response.ok) return data;

  // our own errors have a text detail; a 422 has a list
  throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong. Try again.");
}
