const PREFIX = "custom_value:";
const safePart = part => part && !["__proto__", "constructor", "prototype"].includes(part);

export function getPath(value, path) {
  for (const part of path.split(".")) {
    if (!safePart(part) || value == null || !Object.hasOwn(value, part)) return undefined;
    value = value[part];
  }
  return value;
}

function projectPaths(row, paths, presence) {
  const result = {};
  for (const path of paths) {
    const parts = path.split(".");
    if (!parts.every(safePart)) continue;
    let value = getPath(row, path);
    if (value == null) continue;
    if (typeof value === "object") {
      if (path !== presence || !Object.keys(value).length) continue;
      value = {_present: true};
    }
    let node = result;
    for (const part of parts.slice(0, -1)) {
      if (!node[part] || typeof node[part] !== "object") node[part] = {};
      node = node[part];
    }
    const leaf = parts.at(-1);
    if (!node[leaf] || typeof node[leaf] !== "object") node[leaf] = value;
  }
  return result;
}

function customValue(value, paths) {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const projected = projectPaths(value, paths);
    return !Object.keys(projected).length && paths.includes("") && Object.keys(value).length
      ? {_present: true} : projected;
  }
  return paths.includes("") && !Array.isArray(value) ? value ?? null : null;
}

export function listProjector(fields) {
  const direct = [];
  const byLabel = new Map();
  for (const path of fields.list) {
    if (!path.startsWith(PREFIX)) {
      direct.push(path);
      continue;
    }
    const [label, ...parts] = path.slice(PREFIX.length).split(".");
    if (!byLabel.has(label)) byLabel.set(label, []);
    byLabel.get(label).push(parts.join("."));
  }
  const {collection, label, value} = fields.custom ?? {};
  return row => {
    const projected = projectPaths(row, direct, fields.owner_primary_path);
    if (![collection, label, value].every(safePart) || !Array.isArray(row[collection])) {
      return projected;
    }
    projected[collection] = [];
    for (const item of row[collection]) {
      const name = item?.[label];
      const paths = byLabel.get(name);
      if (!paths) continue;
      const raw = item[value];
      projected[collection].push({
        [label]: name,
        [value]: Array.isArray(raw) ? raw.map(entry => customValue(entry, paths))
          : customValue(raw, paths),
      });
    }
    return projected;
  };
}

export function activityProjector(fields) {
  return row => projectPaths(row, fields.activity);
}
