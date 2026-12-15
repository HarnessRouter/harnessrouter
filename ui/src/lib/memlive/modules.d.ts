declare module 'turndown' {
  interface Options { headingStyle?: string; codeBlockStyle?: string; bulletListMarker?: string; emDelimiter?: string; strongDelimiter?: string; hr?: string }
  export interface RuleNode {
    nodeName: string;
    firstChild: RuleNode | null;
    parentNode: RuleNode | null;
    nextSibling: RuleNode | null;
    childNodes: ArrayLike<RuleNode>;
    children: ArrayLike<RuleNode>;
    textContent: string | null;
    getAttribute(name: string): string | null;
  }
  export default class TurndownService {
    constructor(options?: Options);
    addRule(name: string, rule: { filter: (node: RuleNode) => boolean; replacement: (content: string, node: RuleNode) => string }): void;
    turndown(html: string): string;
  }
}

declare module 'node-diff3' {
  export interface Region<T> { ok?: T[]; conflict?: { a: T[]; o: T[]; b: T[] } }
  export function diff3Merge<T>(a: T[], o: T[], b: T[], options?: { excludeFalseConflicts?: boolean }): Region<T>[];
}
