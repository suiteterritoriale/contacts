/** Read the people of a pasted list of email addresses. */

import { isEmail } from "./utils";

export interface ListedPerson {
  email: string;
  name?: string;
}

export interface EmailList {
  /** Each person once, in the order of the text. */
  people: ListedPerson[];
  duplicateCount: number;
  /** The parts of the text that hold no address the server accepts. */
  unreadable: string[];
}

const ADDRESS = /<\s*([^\s<>]+@[^\s<>]+)\s*>|[^\s@,;<>"()]+@[^\s@,;<>"()]*[^\s@,;<>"().]/g;

/** What the server accepts: no accent before the @, and a domain with a dot. */
const ACCEPTED =
  /^[\w!#$%&'*+/=?^`{}|~-]+(\.[\w!#$%&'*+/=?^`{}|~-]+)*@([a-z\d\u00a1-\uffff]([a-z\d\u00a1-\uffff-]*[a-z\d\u00a1-\uffff])?\.)+[a-z\u00a1-\uffff][a-z\d\u00a1-\uffff-]*[a-z\d\u00a1-\uffff]$/i;

const MAX_NAME_LENGTH = 255;

const clean = (text: string) =>
  text
    .replace(/["\s]+/g, " ")
    .replace(/^[\s,]+|[\s,]+$/g, "")
    .trim();

/**
 * Read a list as mail apps and spreadsheets copy it. The addresses are
 * separated by commas, semicolons, spaces or new lines. A name is read from
 * `Name <address>`, or from the cells before the address on its row.
 */
export const parseEmailList = (text: string): EmailList => {
  const people = new Map<string, ListedPerson>();
  const unreadable: string[] = [];
  let duplicateCount = 0;

  /** Keep the text between two addresses, and give the name it ends with. */
  const readBetween = (between: string, isNamed: boolean) => {
    const parts = between.split(/[;\r\n]+/);
    let name = isNamed ? parts.pop()! : "";
    // A comma can be part of a name ("Morel, Claire"), but an @ cannot.
    const lastBroken = name.lastIndexOf("@");
    if (lastBroken >= 0) {
      const end = name.indexOf(",", lastBroken);
      parts.push(end < 0 ? name : name.slice(0, end));
      name = end < 0 ? "" : name.slice(end);
    }
    unreadable.push(...parts.map(clean).filter((part) => /[\p{L}\p{N}]/u.test(part)));
    return clean(name).slice(0, MAX_NAME_LENGTH);
  };

  const source = text.replace(/mailto:/gi, "");
  let position = 0;
  for (const match of source.matchAll(ADDRESS)) {
    const between = source.slice(position, match.index);
    position = match.index + match[0].length;
    const email = match[1] ?? match[0];
    const name = readBetween(between, match[1] !== undefined || between.endsWith("\t"));
    if (!ACCEPTED.test(email)) {
      unreadable.push(email);
      continue;
    }
    const key = email.toLowerCase();
    if (people.has(key)) duplicateCount += 1;
    else people.set(key, name && name !== email ? { email, name } : { email });
  }
  readBetween(source.slice(position), false);
  return { people: [...people.values()], duplicateCount, unreadable };
};

/** Whether a pasted text is a list, and not one address or a search. */
export const isEmailList = (text: string) =>
  !isEmail(text) && parseEmailList(text).people.length > 0;
