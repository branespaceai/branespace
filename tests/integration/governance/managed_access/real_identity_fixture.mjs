// Disposable pinned ID application, reached over real private-CA HTTPS.
import { readFile, writeFile, unlink, rename } from 'node:fs/promises';
import { createServer } from 'node:https';
import { DatabaseSync } from 'node:sqlite';
import { randomBytes } from 'node:crypto';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { join, resolve, extname } from 'node:path';

const input = JSON.parse(await readFile(process.argv[2], 'utf8'));
const output = process.argv[3];
const require = createRequire(join(input.web_root, 'apps/id/package.json'));
const { betterAuth } = await import(pathToFileURL(require.resolve('better-auth')));
const { getMigrations } = await import(pathToFileURL(require.resolve('better-auth/db/migration')));
const { toNodeHandler } = await import(pathToFileURL(require.resolve('better-auth/node')));
const { identityOptions, createIdentity } = await import(pathToFileURL(join(input.web_root, 'apps/id/src/auth/config.ts')));
const { identityHandler } = await import(pathToFileURL(join(input.web_root, 'apps/id/src/http/handler.ts')));
let database;
let runtimeDatabase;
if (input.postgres) {
  const pg = require('pg');
  const { postgresConfiguration } = await import(pathToFileURL(join(input.web_root, 'apps/id/src/runtimes/node/database.ts')));
  const transport = input.postgres.ca_file
    ? { mode: 'verified-tls', certificateAuthority: await readFile(input.postgres.ca_file, 'utf8') }
    : { mode: 'loopback-development' };
  const pool = async (path) => new pg.Pool(postgresConfiguration((await readFile(path, 'utf8')).trim(), transport));
  database = await pool(input.postgres.owner_url_file);
  runtimeDatabase = await pool(input.postgres.runtime_url_file);
  await database.query(await readFile(join(input.web_root, 'apps/id/migrations/postgres/0001_identity.sql'), 'utf8'));
} else {
  database = new DatabaseSync(':memory:');
}
let handler = async () => new Response(null, { status: 503 });
const server = createServer({ cert: await readFile(input.certificate_file), key: await readFile(input.key_file) },
  toNodeHandler((request) => handler(request)));
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const issuer = `https://127.0.0.1:${server.address().port}`;
const resource = input.resource ?? 'https://workspace.example.invalid';
const config = { database, issuer, coreResource: resource, secret: randomBytes(48).toString('base64url') };
if (!input.postgres) await (await getMigrations(identityOptions(config, true))).runMigrations();
const operator = betterAuth(identityOptions(config, true));
const accounts = [];
for (const name of ['Alice', 'Bob', 'Captain']) {
  const account = { name, email: `${name.toLowerCase()}@example.invalid`, password: randomBytes(32).toString('base64url') };
  const created = await operator.api.signUpEmail({ body: account });
  accounts.push({ ...account, subject: created.user.id });
}
const session = await operator.api.signInEmail({ body: accounts[0], returnHeaders: true });
const headers = new Headers({ cookie: session.headers.getSetCookie().map((value) => value.split(';')[0]).join('; ') });
const client = await operator.api.adminCreateOAuthClient({ headers, body: {
  client_name: 'Three-user native proof', redirect_uris: input.callbacks,
  application_type: 'native', token_endpoint_auth_method: 'none', scope: 'openid branespace:connect',
  grant_types: ['authorization_code'], response_types: ['code'], require_pkce: true, skip_consent: false,
} });
await operator.api.adminCreateOAuthResource({ headers, body: { identifier: resource, name: 'Managed workspace proof',
  accessTokenTtl: 300, signingAlgorithm: 'ES256', allowedScopes: ['openid', 'branespace:connect'] } });
await operator.api.adminLinkClientResource({ headers, params: { identifier: resource, client_id: client.client_id } });
await operator.api.signOut({ headers });
if (input.postgres) {
  const pg = require('pg');
  const schema = pg.escapeIdentifier(input.postgres.schema);
  const role = pg.escapeIdentifier(input.postgres.runtime_role);
  await database.query(`GRANT USAGE ON SCHEMA ${schema} TO ${role}`);
  await database.query(`GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ${schema} TO ${role}`);
  await database.query(`GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA ${schema} TO ${role}`);
  await database.query(`REVOKE INSERT, UPDATE, DELETE ON id_schema_migrations FROM ${role}`);
  await database.end();
  database = runtimeDatabase;
  config.database = database;
}
const assetsRoot = input.assets_root ? resolve(input.assets_root) : null;
const mime = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml' };
handler = identityHandler(createIdentity(config), assetsRoot ? async (request) => {
  if (!['GET', 'HEAD'].includes(request.method)) return new Response(null, { status: 405 });
  const pathname = decodeURIComponent(new URL(request.url).pathname);
  const path = resolve(assetsRoot, pathname.startsWith('/assets/') ? pathname.slice(1) : 'index.html');
  if (!path.startsWith(`${assetsRoot}/`)) return new Response(null, { status: 404 });
  try {
    return new Response(request.method === 'HEAD' ? null : await readFile(path), { headers: { 'Content-Type': mime[extname(path)] ?? 'application/octet-stream' } });
  } catch { return new Response(null, { status: 404 }); }
} : undefined);
const readyOutput = output + '.preparing';
await writeFile(readyOutput, JSON.stringify({ issuer, resource, client_id: client.client_id, accounts }), { mode: 0o600, flag: 'wx' });
await rename(readyOutput, output);
process.stdout.write('Disposable three-account HTTPS identity fixture ready.\n');
for (const signal of ['SIGTERM', 'SIGINT']) process.once(signal, () => {
  server.closeAllConnections();
  server.close(async () => {
    if (input.postgres) await database.end(); else database.close();
    await unlink(output).catch(() => undefined);
  });
});
