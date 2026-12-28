import { CallPage } from "./CallPage";
import { ReplaysPage } from "./ReplaysPage";
import { ResultsPage } from "./ResultsPage";
import { StaffPage } from "./StaffPage";

const PAGES = [
  ["/", "Call", CallPage],
  ["/recorded", "Recorded calls", ReplaysPage],
  ["/results", "Results", ResultsPage],
  ["/staff", "Staff", StaffPage],
] as const;

export function App({ path = window.location.pathname }: { path?: string }) {
  const Page = PAGES.find(([href]) => href === path)?.[2];
  return (
    <>
      <header>
        <span className="brand">Switchboard</span>
        <nav aria-label="Pages">
          {PAGES.map(([href, name]) => (
            <a key={href} href={href} aria-current={href === path ? "page" : undefined}>
              {name}
            </a>
          ))}
        </nav>
      </header>
      <main>{Page ? <Page /> : <h1>There is no such page.</h1>}</main>
    </>
  );
}
