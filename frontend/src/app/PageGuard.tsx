import { Component, type ReactNode } from "react";

/** Keeps a failure inside one page, so navigation and the assistant carry on working. */
export class PageGuard extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="notice error" role="alert">
        <p>
          This page couldn’t be shown. Your records are safe, because nothing is
          saved while a page is being drawn.
        </p>
        <button
          type="button"
          className="secondary"
          onClick={() => location.reload()}
        >
          Reload Kosh
        </button>
      </div>
    );
  }
}
