export function originOf(input) {
  const text = input.trim();
  if (!/^https?:\/\/[^/\\\s@?#]+\/?$/i.test(text)) throw Error("ADDRESS_INVALID");
  const url = new URL(text);
  return url.origin;
}

export function permissionFor(origin) {
  const {protocol, hostname} = new URL(origin);
  return `${protocol}//${hostname}/*`;
}

export function sitePermissions(origin, site) {
  return [...new Set([permissionFor(origin), ...(site ? [permissionFor(site.origin)] : [])])];
}
