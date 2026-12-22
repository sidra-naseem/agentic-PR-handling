// The Worker re-reads the signed-in user from D1 on every request. withUsers makes a test's fake D1 answer that one
// lookup from `users` (by UserID) and pass every other statement through untouched, so existing assertions on
// recorded calls still hold. Register a customer user with users.set(2, ...).
export const users = new Map([[1, { Email: "a@x.com", IsAdmin: 1, CustomerID: null, SessionsRevokedAt: 0 }]]);

export const hits = []; // the fake RateHits table: { Key, At }

export function withUsers(env) {
  hits.length = 0;
  env.DB ??= { prepare() { throw new Error("unexpected query"); } };
  const orig = env.DB.prepare;
  env.DB.prepare = function (sql) {
    const rate = /RateHits/.test(sql);
    if (!rate && !/FROM Users WHERE UserID=/.test(sql)) return orig.call(this, sql);
    const stmt = { args: [] };
    stmt.bind = (...a) => { stmt.args = a; return stmt; };
    if (rate) {
      stmt.all = async () => ({ results: hits.filter((h) => h.Key === stmt.args[0] && h.At > stmt.args[1]).sort((a, b) => a.At - b.At) });
      stmt.run = async () => {
        if (/^DELETE/.test(sql)) { for (let i = hits.length - 1; i >= 0; i--) if (hits[i].At <= stmt.args[0]) hits.splice(i, 1); }
        else hits.push({ Key: stmt.args[0], At: stmt.args[1] });
        return { meta: { changes: 1 } };
      };
      return stmt;
    }
    stmt.all = async () => ({ results: users.has(stmt.args[0]) ? [users.get(stmt.args[0])] : [] });
    return stmt;
  };
  return env;
}
