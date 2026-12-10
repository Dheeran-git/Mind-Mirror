import { getToken } from "./github";

/** The tab `/app` opens on when the URL names none: the repository overview
 *  for someone signed in, the Playground (which needs no sign-in) otherwise. */
export function defaultTab(): string {
  return getToken() ? "#overview" : "#playground";
}
