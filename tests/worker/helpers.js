// The Worker re-reads the signed-in user from D1 on every request. withUsers makes a test's fake D1 answer that one
// lookup from `users` (by UserID) and pass every other statement through untouched, so existing assertions on
// recorded calls still hold. Register a customer user with users.set(2, ...).
export const users = new Map([[1, { Email: "a@x.com", IsAdmin: 1, CustomerID: null, SessionsRevokedAt: 0 }]]);

export function withUsers(env) {
  env.DB ??= { prepare() { throw new Error("unexpected query"); } };
  const orig = env.DB.prepare;
  env.DB.prepare = function (sql) {
    if (!/FROM Users WHERE UserID=/.test(sql)) return orig.call(this, sql);
    const stmt = { args: [] };
    stmt.bind = (...a) => { stmt.args = a; return stmt; };
    stmt.all = async () => ({ results: users.has(stmt.args[0]) ? [users.get(stmt.args[0])] : [] });
    return stmt;
  };
  return env;
}
