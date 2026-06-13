import { render } from "solid-js/web";

import { App } from "./host/App";
import "./styles/tokens.css";
import "./styles/layout.css";

const root = document.getElementById("root");

if (!(root instanceof HTMLElement)) {
  throw new Error("branespace shell root element was not found.");
}

render(() => <App />, root);
