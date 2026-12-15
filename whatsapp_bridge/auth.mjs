import { Database } from 'node:sqlite';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { BufferJSON, initAuthCreds, proto } from 'baileys';

export function openAuth(folder) {
  mkdirSync(folder, { recursive: true, mode: 0o700 });
  const db = new Database(join(folder, 'auth.sqlite3'));
  db.exec(`
    PRAGMA journal_mode=DELETE;
    PRAGMA synchronous=FULL;
    CREATE TABLE IF NOT EXISTS creds(singleton INTEGER PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS signal_keys(type TEXT, id TEXT, payload TEXT NOT NULL, PRIMARY KEY(type,id));
  `);
  const decode = value => JSON.parse(value, BufferJSON.reviver);
  const encode = value => JSON.stringify(value, BufferJSON.replacer);
  const row = db.prepare('SELECT payload FROM creds WHERE singleton=1').get();
  const creds = row ? decode(row.payload) : initAuthCreds();
  const select = db.prepare('SELECT payload FROM signal_keys WHERE type=? AND id=?');
  const listIds = db.prepare('SELECT id FROM signal_keys WHERE type=?');
  const list = db.prepare('SELECT id,payload FROM signal_keys WHERE type=?');
  const upsert = db.prepare('INSERT OR REPLACE INTO signal_keys VALUES(?,?,?)');
  const remove = db.prepare('DELETE FROM signal_keys WHERE type=? AND id=?');
  const valueFrom = (type, payload) => {
    const value = decode(payload);
    return type === 'app-state-sync-key' ? proto.Message.AppStateSyncKeyData.fromObject(value) : value;
  };
  return {
    state: {
      creds,
      keys: {
        async get(type, ids) {
          const found = Object.create(null);
          for (const id of ids) {
            const entry = select.get(type, id);
            if (!entry) continue;
            found[id] = valueFrom(type, entry.payload);
          }
          return found;
        },
        async set(data) {
          db.exec('BEGIN');
          try {
            for (const [type, values] of Object.entries(data)) {
              for (const [id, value] of Object.entries(values)) {
                if (value == null) remove.run(type, id);
                else upsert.run(type, id, encode(value));
              }
            }
            db.exec('COMMIT');
          } catch (error) {
            db.exec('ROLLBACK');
            throw error;
          }
        },
        async *listIds(type) {
          for (const row of listIds.iterate(type)) yield row.id;
        },
        async *list(type) {
          for (const row of list.iterate(type)) yield [row.id, valueFrom(type, row.payload)];
        },
      },
    },
    save() { db.prepare('INSERT OR REPLACE INTO creds VALUES(1,?)').run(encode(creds)); },
    close() { db.close(); },
  };
}
