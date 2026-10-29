const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const DIGEST = /^[0-9a-f]{64}$/;

export function validateIndex(value, now = Date.now()) {
  if (!value || value.version !== 1 || !DIGEST.test(value.policyDigest) ||
      !Number.isSafeInteger(value.generatedAt) || value.generatedAt > now + 5000 ||
      now - value.generatedAt > 60000 || !Array.isArray(value.entries)) return null;
  const identities = new Set(), numbers = new Set();
  for (const row of value.entries) {
    if (!row || typeof row !== "object") return null;
    const numberKey = JSON.stringify([row.localProjectId, row.number]);
    if (!UUID.test(row.threadId) || !UUID.test(row.localProjectId) ||
        typeof row.linkedProjectId !== "string" || !row.linkedProjectId.startsWith("g-p-") ||
        !Number.isSafeInteger(row.number) || row.number < 1 ||
        typeof row.title !== "string" || !row.title.startsWith(`${row.number}.`) ||
        row.title.length <= `${row.number}.`.length || identities.has(row.threadId) ||
        numbers.has(numberKey)) return null;
    identities.add(row.threadId);
    numbers.add(numberKey);
  }
  return value;
}

export function taskIdentity(task) {
  const summary = task?.kind === "local" ? task.summary : null;
  return summary && summary.hostId === "local" ? {
    threadId: summary.conversationId, hostId: summary.hostId, title: summary.title,
  } : null;
}

export function sortManagedRows(rows, rawIndex, context, now = Date.now()) {
  const index = validateIndex(rawIndex, now);
  if (typeof window !== "undefined" && globalThis.codexNumberingReadOnly?.verifyMode) {
    const diagnostics = globalThis.__cnpbNumberingDiagnostics ??= {};
    diagnostics[context.projectId] = {context, validIndex: Boolean(index),
      inputRows: rows.map(row => ({key: row.key, kind: row.kind, identity: row.managedIdentity}))};
  }
  if (!index || context.presentation !== "sidebar" ||
      context.navigationListId !== `chatgpt:unified-project:${context.projectId}:recent`) return rows;
  const allowed = new Map(index.entries.filter(entry =>
    entry.localProjectId === context.localProjectId &&
    entry.linkedProjectId === context.projectId).map(entry => [entry.threadId, entry]));
  const selected = [], identities = new Set();
  for (let slot = 0; slot < rows.length; slot++) {
    const row = rows[slot], identity = row.managedIdentity;
    const entry = identity && allowed.get(identity.threadId);
    if (row.kind !== "local" || identity?.hostId !== "local" || !entry ||
        identity.title !== entry.title || row.key !== `codex:thread:local:${entry.threadId}`) continue;
    if (identities.has(entry.threadId)) return rows;
    identities.add(entry.threadId);
    selected.push({slot, row, number: entry.number});
  }
  const sorted = selected.slice().sort((a, b) => a.number - b.number);
  if (typeof window !== "undefined" && globalThis.codexNumberingReadOnly) {
    const diagnostics = globalThis.__cnpbNumberingDiagnostics ??= {};
    diagnostics[context.projectId] = {...diagnostics[context.projectId], numbers: sorted.map(entry => entry.number),
      threadIds: sorted.map(entry => entry.row.managedIdentity.threadId),
      count: sorted.length, generation: index.generatedAt, observedAt: now};
  }
  if (selected.every((entry, i) => entry.row === sorted[i].row)) return rows;
  const result = rows.slice();
  selected.forEach((entry, i) => { result[entry.slot] = sorted[i].row; });
  return result;
}

export function createUseIndex(React, read = () => globalThis.codexNumberingReadOnly?.read()) {
  return function useIndex() {
    const [index, setIndex] = React.useState(null);
    React.useEffect(() => {
      let active = true, last = "";
      const refresh = async () => {
        let next = null;
        try { next = validateIndex(await read()); } catch {}
        const serialized = JSON.stringify(next);
        if (active && serialized !== last) { last = serialized; setIndex(next); }
      };
      refresh();
      const timer = setInterval(refresh, 1000);
      return () => { active = false; clearInterval(timer); };
    }, []);
    return index;
  };
}
