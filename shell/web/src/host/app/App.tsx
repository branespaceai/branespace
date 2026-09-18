import { ShellRoot } from "./ShellRoot";
import type { ShellBootstrapResult } from "../../bootstrap/trustedShellBootstrap";

interface AppProps {
  bootstrap: ShellBootstrapResult;
}

export function App(props: AppProps) {
  return <ShellRoot bootstrap={props.bootstrap} />;
}
