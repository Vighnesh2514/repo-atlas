import type { ReactNode } from "react";

export function Wrapper({ children }: { children: ReactNode }) {
  return <div>{children}</div>;
}

export class Badge extends React.Component<{ text: string }> {
  render() {
    return <span>{this.props.text}</span>;
  }
}
