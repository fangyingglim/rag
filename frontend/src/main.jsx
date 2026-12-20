import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./style.css";

// puts the page into <div id="root"> in index.html
createRoot(document.getElementById("root")).render(<App />);
