//! TOTP second factor, recovery codes and MFA endpoints.
//! Uses the standard authenticator parameters: SHA-1, 6 digits, 30 seconds.
use crate::web::{
    hash, hash_permit, prune_failures, random, rate_key, record_failure, throttled, token, Db,
    Failures, SESSION_SECONDS,
};
use argon2::{Argon2, PasswordHash, PasswordVerifier};
use axum::{
    extract::State,
    http::{header, HeaderMap, HeaderValue, StatusCode as Code},
    response::{IntoResponse, Response},
    Json,
};
use rand::{rngs::OsRng, RngCore};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use serde_json::{json, Value};
use std::time::{SystemTime, UNIX_EPOCH};

const PERIOD: u64 = 30;
const DIGITS: u32 = 1_000_000;
const RECOVERY_COUNT: usize = 8;
const RECOVERY_CHARS: usize = 20;
const PENDING_SECONDS: i64 = 600;
pub(crate) const CHALLENGE_SECONDS: i64 = 300;
const WINDOW_STEPS: i64 = 1;

type Error = (Code, &'static str);
const ERR: Error = (Code::INTERNAL_SERVER_ERROR, "Kesalahan database.");
const AUTH: Error = (Code::UNAUTHORIZED, "Sesi berakhir.");
const INVALID: Error = (Code::BAD_REQUEST, "Permintaan tidak valid.");
const BAD_CODE: Error = (Code::FORBIDDEN, "Kode verifikasi dua faktor salah.");
const EXPIRED: Error = (
    Code::UNAUTHORIZED,
    "Sesi verifikasi dua faktor berakhir. Silakan masuk kembali.",
);
const TOO_MANY: Error = (
    Code::TOO_MANY_REQUESTS,
    "Terlalu banyak percobaan. Coba lagi dalam satu menit.",
);

fn db_err(e: rusqlite::Error) -> Error {
    crate::log::event(
        "error",
        "database.error",
        json!({"operation": "mfa", "code": e.sqlite_error_code().map(|c| format!("{c:?}")), "message": e.to_string()}),
    );
    ERR
}

fn lock<'a>(state: &'a Db) -> Result<std::sync::MutexGuard<'a, (Connection, Failures)>, Error> {
    state.lock().map_err(|_| {
        crate::log::event("error", "database.lock", json!({"operation": "mfa"}));
        ERR
    })
}

pub(crate) fn now_seconds() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn random_bytes(count: usize) -> Vec<u8> {
    let mut bytes = vec![0; count];
    OsRng.fill_bytes(&mut bytes);
    bytes
}

const BASE32: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

fn base32_encode(data: &[u8]) -> String {
    let mut out = String::new();
    let mut buffer: u32 = 0;
    let mut bits = 0;
    for &byte in data {
        buffer = ((buffer << 8) | u32::from(byte)) & 0xffff;
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(BASE32[((buffer >> bits) & 31) as usize] as char);
        }
    }
    if bits > 0 {
        out.push(BASE32[((buffer << (5 - bits)) & 31) as usize] as char);
    }
    out
}

fn base32_decode(text: &str) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let mut buffer: u32 = 0;
    let mut bits = 0;
    for ch in text.chars() {
        if matches!(ch, ' ' | '-' | '=' | '\t' | '\n' | '\r') {
            continue;
        }
        if !ch.is_ascii() {
            return None;
        }
        let value = match ch.to_ascii_uppercase() {
            c @ 'A'..='Z' => c as u8 - b'A',
            c @ '2'..='7' => c as u8 - b'2' + 26,
            _ => return None,
        } as u32;
        buffer = ((buffer << 5) | value) & 0xffff;
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            out.push(((buffer >> bits) & 0xff) as u8);
        }
    }
    if bits > 0 && (buffer & ((1 << bits) - 1)) != 0 {
        return None;
    }
    Some(out)
}

pub(crate) fn generate_secret() -> String {
    base32_encode(&random_bytes(20))
}

pub(crate) fn otpauth_uri(name: &str, secret: &str) -> String {
    format!(
        "otpauth://totp/HeraPanel:{name}?secret={secret}&issuer=HeraPanel&algorithm=SHA1&digits=6&period=30"
    )
}

fn sha1(data: &[u8]) -> [u8; 20] {
    let mut h: [u32; 5] = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0];
    let bit_len = (data.len() as u64) * 8;
    let mut msg = data.to_vec();
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in msg.as_chunks::<64>().0 {
        let mut w = [0u32; 80];
        for (i, word) in w.iter_mut().take(16).enumerate() {
            *word = u32::from_be_bytes([
                chunk[4 * i],
                chunk[4 * i + 1],
                chunk[4 * i + 2],
                chunk[4 * i + 3],
            ]);
        }
        for i in 16..80 {
            w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
        }
        let (mut a, mut b, mut c, mut d, mut e) = (h[0], h[1], h[2], h[3], h[4]);
        for (i, word) in w.iter().enumerate() {
            let (f, k) = match i {
                0..=19 => ((b & c) | ((!b) & d), 0x5A827999),
                20..=39 => (b ^ c ^ d, 0x6ED9EBA1),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1BBCDC),
                _ => (b ^ c ^ d, 0xCA62C1D6),
            };
            let temp = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(*word);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = temp;
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
    }
    let mut out = [0u8; 20];
    for (i, word) in h.iter().enumerate() {
        out[4 * i..4 * i + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

fn hmac_sha1(key: &[u8], message: &[u8]) -> [u8; 20] {
    let mut block = [0u8; 64];
    if key.len() > 64 {
        block[..20].copy_from_slice(&sha1(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let mut inner = Vec::with_capacity(64 + message.len());
    let mut outer = Vec::with_capacity(64 + 20);
    for byte in block {
        inner.push(byte ^ 0x36);
        outer.push(byte ^ 0x5c);
    }
    inner.extend_from_slice(message);
    outer.extend_from_slice(&sha1(&inner));
    sha1(&outer)
}

fn hotp(key: &[u8], counter: u64) -> u32 {
    let mac = hmac_sha1(key, &counter.to_be_bytes());
    let offset = usize::from(mac[19] & 0x0f);
    let binary = ((u32::from(mac[offset]) & 0x7f) << 24)
        | (u32::from(mac[offset + 1]) << 16)
        | (u32::from(mac[offset + 2]) << 8)
        | u32::from(mac[offset + 3]);
    binary % DIGITS
}

pub(crate) fn verify_totp(secret: &str, code: &str, last_step: i64, now: i64) -> Option<i64> {
    let code = code.trim();
    if code.len() != 6 || !code.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let key = base32_decode(secret)?;
    let step = (now.max(0) as u64 / PERIOD) as i64;
    for delta in -WINDOW_STEPS..=WINDOW_STEPS {
        let candidate = step + delta;
        if candidate < 0 || candidate <= last_step {
            continue;
        }
        let expected = format!("{:06}", hotp(&key, candidate as u64));
        let diff = expected
            .bytes()
            .zip(code.bytes())
            .fold(0u8, |acc, (a, b)| acc | (a ^ b));
        if diff == 0 {
            return Some(candidate);
        }
    }
    None
}

const RECOVERY_ALPHABET: &[u8; 32] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

fn generate_recovery_codes() -> Vec<String> {
    (0..RECOVERY_COUNT)
        .map(|_| {
            let bytes = random_bytes(RECOVERY_CHARS);
            let mut code = String::new();
            for (index, byte) in bytes.iter().enumerate() {
                if index > 0 && index % 5 == 0 {
                    code.push('-');
                }
                code.push(RECOVERY_ALPHABET[usize::from(*byte) & 31] as char);
            }
            code
        })
        .collect()
}

fn normalize_recovery(code: &str) -> String {
    code.chars()
        .filter(|c| *c != '-' && !c.is_whitespace())
        .collect::<String>()
        .to_ascii_uppercase()
}

fn recovery_digest(code: &str) -> String {
    hash(&normalize_recovery(code))
}

pub(crate) enum Verified {
    Totp,
    Recovery,
}

/// Checks a TOTP or single-use recovery code and records its use on success.
pub(crate) fn verify_factor(
    db: &Connection,
    user_id: i64,
    code: &str,
    now: i64,
) -> Result<Option<Verified>, Error> {
    let row: Option<(String, i64, i64)> = db
        .query_row(
            "SELECT secret,last_step,enabled FROM mfa WHERE user_id=?",
            [user_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .map_err(db_err)?;
    let Some((secret, last_step, enabled)) = row else {
        return Ok(None);
    };
    if enabled != 1 {
        return Ok(None);
    }
    let trimmed = code.trim();
    if let Some(step) = verify_totp(&secret, trimmed, last_step, now) {
        let changed = db
            .execute(
                "UPDATE mfa SET last_step=? WHERE user_id=? AND last_step<? AND enabled=1",
                params![step, user_id, step],
            )
            .map_err(db_err)?;
        if changed == 1 {
            return Ok(Some(Verified::Totp));
        }
        // The code was already used, or the factor was disabled concurrently.
        return Ok(None);
    }
    if normalize_recovery(trimmed).len() != RECOVERY_CHARS {
        return Ok(None);
    }
    let digest = recovery_digest(trimmed);
    let changed = db
        .execute(
            "DELETE FROM mfa_recovery WHERE user_id=? AND digest=? AND used=0",
            params![user_id, digest],
        )
        .map_err(db_err)?;
    if changed == 1 {
        Ok(Some(Verified::Recovery))
    } else {
        Ok(None)
    }
}

pub(crate) fn enabled(db: &Connection, user_id: i64) -> rusqlite::Result<bool> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM mfa WHERE user_id=? AND enabled=1)",
        [user_id],
        |r| r.get(0),
    )
}

/// Starts a short-lived login challenge after the password was accepted.
pub(crate) fn create_challenge(db: &Connection, user_id: i64) -> rusqlite::Result<String> {
    db.execute(
        "DELETE FROM mfa_challenges WHERE expires<=unixepoch() OR user_id=?",
        [user_id],
    )?;
    let raw = random();
    let expires = now_seconds() + CHALLENGE_SECONDS;
    db.execute(
        "INSERT INTO mfa_challenges(digest,user_id,expires) VALUES(?,?,?)",
        params![hash(&raw), user_id, expires],
    )?;
    Ok(raw)
}

fn session_user(db: &Connection, key: &str) -> Result<(i64, String), Error> {
    db.query_row(
        "SELECT a.id,a.name FROM actors a JOIN sessions s ON a.id=s.user_id WHERE s.digest=? AND s.expires>unixepoch()",
        [key],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
    .optional()
    .map_err(db_err)?
    .ok_or(AUTH)
}

fn begin_attempt(failures: &mut Failures, key: &str) -> Result<(), Error> {
    prune_failures(failures);
    if throttled(failures, key) {
        return Err(TOO_MANY);
    }
    record_failure(failures, key);
    Ok(())
}

async fn password_matches(digest: String, password: String) -> Result<bool, Error> {
    if password.is_empty() || password.len() > 128 {
        return Ok(false);
    }
    let permit = hash_permit().await;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        PasswordHash::new(&digest).is_ok_and(|hash| {
            Argon2::default()
                .verify_password(password.as_bytes(), &hash)
                .is_ok()
        })
    })
    .await
    .map_err(|_| ERR)
}

async fn setup(state: Db, key: String, password: String) -> Result<Json<Value>, Error> {
    if password.len() > 128 {
        return Err(INVALID);
    }
    let (user_id, name, digest, limit) = {
        let mut guard = lock(&state)?;
        let (user_id, name) = session_user(&guard.0, &key)?;
        let enabled: Option<i64> = guard
            .0
            .query_row("SELECT enabled FROM mfa WHERE user_id=?", [user_id], |r| {
                r.get(0)
            })
            .optional()
            .map_err(db_err)?;
        if enabled == Some(1) {
            return Err((Code::CONFLICT, "Verifikasi dua faktor sudah aktif."));
        }
        let limit = rate_key("mfa-setup", user_id);
        if let Err(error) = begin_attempt(&mut guard.1, &limit) {
            crate::log::event(
                "warn",
                "security.mfa_setup_failed",
                json!({"actor": user_id, "reason": "throttled"}),
            );
            return Err(error);
        }
        let digest: String = guard
            .0
            .query_row("SELECT digest FROM users WHERE id=?", [user_id], |r| {
                r.get(0)
            })
            .map_err(db_err)?;
        (user_id, name, digest, limit)
    };
    if !password_matches(digest, password).await? {
        crate::log::event(
            "warn",
            "security.mfa_setup_failed",
            json!({"actor": user_id, "reason": "password"}),
        );
        return Err((Code::FORBIDDEN, "Kata sandi saat ini salah."));
    }
    let mut guard = lock(&state)?;
    let (still_user, _) = session_user(&guard.0, &key)?;
    if still_user != user_id {
        return Err(AUTH);
    }
    let enabled: Option<i64> = guard
        .0
        .query_row("SELECT enabled FROM mfa WHERE user_id=?", [user_id], |r| {
            r.get(0)
        })
        .optional()
        .map_err(db_err)?;
    if enabled == Some(1) {
        return Err((Code::CONFLICT, "Verifikasi dua faktor sudah aktif."));
    }
    let secret = generate_secret();
    let expires = now_seconds() + PENDING_SECONDS;
    guard
        .0
        .execute(
            "INSERT INTO mfa(user_id,secret,pending,pending_expires,last_step,enabled)
             VALUES(?1,'',?2,?3,0,0)
             ON CONFLICT(user_id) DO UPDATE SET
               secret='',pending=excluded.pending,pending_expires=excluded.pending_expires,last_step=0,enabled=0",
            params![user_id, secret, expires],
        )
        .map_err(db_err)?;
    let uri = otpauth_uri(&name, &secret);
    guard.1.remove(&limit);
    crate::log::event("info", "security.mfa_setup", json!({"actor": user_id}));
    Ok(Json(
        json!({"secret": secret, "uri": uri, "expires_in": PENDING_SECONDS}),
    ))
}

fn enable(state: Db, key: String, code: &str) -> Result<Json<Value>, Error> {
    if code.len() > 64 {
        return Err(INVALID);
    }
    let mut guard = lock(&state)?;
    let (user_id, _) = session_user(&guard.0, &key)?;
    let limit = rate_key("mfa-enable", user_id);
    if let Err(error) = begin_attempt(&mut guard.1, &limit) {
        crate::log::event(
            "warn",
            "security.mfa_enable_failed",
            json!({"actor": user_id, "reason": "throttled"}),
        );
        return Err(error);
    }
    let row: Option<(Option<String>, i64, i64)> = guard
        .0
        .query_row(
            "SELECT pending,pending_expires,enabled FROM mfa WHERE user_id=?",
            [user_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .map_err(db_err)?;
    let Some((pending, expires, enabled)) = row else {
        crate::log::event(
            "warn",
            "security.mfa_enable_failed",
            json!({"actor": user_id, "reason": "no_pending"}),
        );
        return Err((
            Code::CONFLICT,
            "Sesi pendaftaran dua faktor berakhir. Mulai ulang pendaftaran.",
        ));
    };
    if enabled == 1 {
        return Err((Code::CONFLICT, "Verifikasi dua faktor sudah aktif."));
    }
    let now = now_seconds();
    let Some(step) = pending
        .as_deref()
        .filter(|_| expires >= now)
        .and_then(|secret| verify_totp(secret, code, 0, now))
    else {
        crate::log::event(
            "warn",
            "security.mfa_enable_failed",
            json!({"actor": user_id, "reason": "code"}),
        );
        return Err(BAD_CODE);
    };
    let transaction = guard.0.transaction().map_err(db_err)?;
    transaction
        .execute(
            "UPDATE mfa SET secret=pending,pending=NULL,pending_expires=0,last_step=?,enabled=1 WHERE user_id=?",
            params![step, user_id],
        )
        .map_err(db_err)?;
    transaction
        .execute("DELETE FROM mfa_recovery WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    transaction
        .execute("DELETE FROM mfa_challenges WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    let codes = generate_recovery_codes();
    for code in &codes {
        transaction
            .execute(
                "INSERT INTO mfa_recovery(user_id,digest,used) VALUES(?,?,0)",
                params![user_id, recovery_digest(code)],
            )
            .map_err(db_err)?;
    }
    let revoked: Vec<String> = {
        let mut statement = transaction
            .prepare("SELECT digest FROM sessions WHERE user_id=? AND digest<>?")
            .map_err(db_err)?;
        let rows = statement
            .query_map(params![user_id, &key], |row| row.get(0))
            .map_err(db_err)?;
        rows.collect::<Result<_, _>>().map_err(db_err)?
    };
    transaction
        .execute(
            "DELETE FROM sessions WHERE user_id=? AND digest<>?",
            params![user_id, &key],
        )
        .map_err(db_err)?;
    transaction.commit().map_err(db_err)?;
    guard.1.remove(&limit);
    drop(guard);
    for session in &revoked {
        crate::management::github::forget(session);
    }
    crate::log::event(
        "info",
        "security.mfa_enabled",
        json!({"actor": user_id, "revoked_sessions": revoked.len()}),
    );
    Ok(Json(json!({"recovery_codes": codes})))
}

async fn disable(
    state: Db,
    key: String,
    password: Option<&str>,
    code: Option<&str>,
) -> Result<Json<Value>, Error> {
    // Missing optional fields fall back to empty values and are rejected by the checks below.
    let password = password.unwrap_or_default().to_owned();
    let code = code.unwrap_or_default();
    if password.len() > 128 || code.len() > 64 {
        return Err(INVALID);
    }
    let (user_id, digest, limit) = {
        let mut guard = lock(&state)?;
        let (user_id, _) = session_user(&guard.0, &key)?;
        let enabled: Option<i64> = guard
            .0
            .query_row("SELECT enabled FROM mfa WHERE user_id=?", [user_id], |r| {
                r.get(0)
            })
            .optional()
            .map_err(db_err)?;
        if enabled != Some(1) {
            crate::log::event(
                "warn",
                "security.mfa_disable_failed",
                json!({"actor": user_id, "reason": "not_active"}),
            );
            return Err((Code::CONFLICT, "Verifikasi dua faktor belum aktif."));
        }
        let limit = rate_key("mfa-disable", user_id);
        if let Err(error) = begin_attempt(&mut guard.1, &limit) {
            crate::log::event(
                "warn",
                "security.mfa_disable_failed",
                json!({"actor": user_id, "reason": "throttled"}),
            );
            return Err(error);
        }
        let digest: String = guard
            .0
            .query_row("SELECT digest FROM users WHERE id=?", [user_id], |r| {
                r.get(0)
            })
            .map_err(db_err)?;
        (user_id, digest, limit)
    };
    if !password_matches(digest, password).await? {
        crate::log::event(
            "warn",
            "security.mfa_disable_failed",
            json!({"actor": user_id, "reason": "password"}),
        );
        return Err((Code::FORBIDDEN, "Kata sandi saat ini salah."));
    }
    let mut guard = lock(&state)?;
    let (still_user, _) = session_user(&guard.0, &key)?;
    if still_user != user_id {
        return Err(AUTH);
    }
    let transaction = guard.0.transaction().map_err(db_err)?;
    if verify_factor(&transaction, user_id, code, now_seconds())?.is_none() {
        crate::log::event(
            "warn",
            "security.mfa_disable_failed",
            json!({"actor": user_id, "reason": "code"}),
        );
        return Err(BAD_CODE);
    }
    transaction
        .execute("DELETE FROM mfa WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    transaction
        .execute("DELETE FROM mfa_recovery WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    transaction
        .execute("DELETE FROM mfa_challenges WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    let revoked: Vec<String> = {
        let mut statement = transaction
            .prepare("SELECT digest FROM sessions WHERE user_id=? AND digest<>?")
            .map_err(db_err)?;
        let rows = statement
            .query_map(params![user_id, &key], |row| row.get(0))
            .map_err(db_err)?;
        rows.collect::<Result<_, _>>().map_err(db_err)?
    };
    transaction
        .execute(
            "DELETE FROM sessions WHERE user_id=? AND digest<>?",
            params![user_id, &key],
        )
        .map_err(db_err)?;
    transaction.commit().map_err(db_err)?;
    guard.1.remove(&limit);
    drop(guard);
    for session in &revoked {
        crate::management::github::forget(session);
    }
    crate::log::event(
        "info",
        "security.mfa_disabled",
        json!({"actor": user_id, "revoked_sessions": revoked.len()}),
    );
    Ok(Json(json!({"enabled": false})))
}

pub async fn manage(
    State(state): State<Db>,
    headers: HeaderMap,
    Json(input): Json<Value>,
) -> Result<Json<Value>, Error> {
    let key = token(&headers).map_err(|_| AUTH)?;
    match input["action"].as_str() {
        Some("setup") => {
            // A missing password is passed as an empty value and rejected by password_matches.
            let password = input["password"].as_str().unwrap_or_default().to_owned();
            setup(state, key, password).await
        }
        Some("enable") => enable(state, key, input["code"].as_str().unwrap_or("")),
        Some("disable") => {
            disable(
                state,
                key,
                input["password"].as_str(),
                input["code"].as_str(),
            )
            .await
        }
        _ => Err(INVALID),
    }
}

fn mfa_token(h: &HeaderMap) -> Option<&str> {
    h.get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| {
            s.split(';')
                .find_map(|x| x.trim().strip_prefix("hera_mfa="))
        })
        .filter(|t| t.len() == 40)
}

fn cookie(value: String) -> Result<HeaderValue, Error> {
    HeaderValue::from_str(&value).map_err(|_| ERR)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LoginCode {
    code: String,
}

/// Completes login started by `/api/login` when TOTP is enabled.
pub async fn login_mfa(
    State(state): State<Db>,
    headers: HeaderMap,
    Json(input): Json<LoginCode>,
) -> Result<Response, Error> {
    if input.code.len() > 64 {
        return Err(INVALID);
    }
    let Some(raw) = mfa_token(&headers) else {
        crate::log::event(
            "warn",
            "security.mfa_login_failed",
            json!({"reason": "challenge"}),
        );
        return Err(EXPIRED);
    };
    let digest = hash(raw);
    let mut guard = lock(&state)?;
    let user_id: Option<i64> = guard
        .0
        .query_row(
            "SELECT c.user_id FROM mfa_challenges c
             JOIN actors a ON a.id=c.user_id
             JOIN mfa m ON m.user_id=c.user_id
             WHERE c.digest=? AND c.expires>unixepoch() AND m.enabled=1",
            [&digest],
            |r| r.get(0),
        )
        .optional()
        .map_err(db_err)?;
    let Some(user_id) = user_id else {
        guard
            .0
            .execute("DELETE FROM mfa_challenges WHERE expires<=unixepoch()", [])
            .map_err(db_err)?;
        crate::log::event(
            "warn",
            "security.mfa_login_failed",
            json!({"reason": "challenge"}),
        );
        return Err(EXPIRED);
    };
    let limit = rate_key("mfa-login", user_id);
    if let Err(error) = begin_attempt(&mut guard.1, &limit) {
        crate::log::event(
            "warn",
            "security.mfa_login_failed",
            json!({"actor": user_id, "reason": "throttled"}),
        );
        return Err(error);
    }
    let now = now_seconds();
    let transaction = guard.0.transaction().map_err(db_err)?;
    let factor = match verify_factor(&transaction, user_id, &input.code, now)? {
        Some(factor) => factor,
        None => {
            crate::log::event(
                "warn",
                "security.mfa_login_failed",
                json!({"actor": user_id, "reason": "code"}),
            );
            return Err(BAD_CODE);
        }
    };
    let raw_session = random();
    let created = transaction
        .execute(
            "INSERT INTO sessions SELECT ?,id,strftime('%s','now')+? FROM actors WHERE id=?",
            params![hash(&raw_session), SESSION_SECONDS, user_id],
        )
        .map_err(db_err)?;
    if created != 1 {
        return Err(AUTH);
    }
    transaction
        .execute("DELETE FROM mfa_challenges WHERE user_id=?", [user_id])
        .map_err(db_err)?;
    transaction.commit().map_err(db_err)?;
    guard.1.remove(&limit);
    drop(guard);
    crate::log::event(
        "info",
        "security.login_success",
        json!({
            "actor": user_id,
            "method": match factor { Verified::Totp => "totp", Verified::Recovery => "recovery" },
        }),
    );
    let mut response = Code::NO_CONTENT.into_response();
    response.headers_mut().append(
        header::SET_COOKIE,
        cookie(format!(
            "hera={raw_session}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS}"
        ))?,
    );
    response.headers_mut().append(
        header::SET_COOKIE,
        HeaderValue::from_static("hera_mfa=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"),
    );
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hotp_matches_rfc4226_vectors() {
        let key = b"12345678901234567890";
        assert_eq!(format!("{:06}", hotp(key, 0)), "755224");
        assert_eq!(format!("{:06}", hotp(key, 1)), "287082");
        assert_eq!(format!("{:06}", hotp(key, 2)), "359152");
        assert_eq!(format!("{:06}", hotp(key, 9)), "520489");
    }

    #[test]
    fn totp_rejects_replay_and_accepts_clock_skew() {
        let secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"; // base32("12345678901234567890")
        assert_eq!(base32_decode(secret).unwrap(), b"12345678901234567890");
        assert_eq!(base32_encode(b"12345678901234567890"), secret);
        // At t=59 the counter is 1: "287082". At t=60 it is 2: "359152".
        assert_eq!(verify_totp(secret, "287082", 0, 59), Some(1));
        assert_eq!(verify_totp(secret, "287082", 1, 59), None, "replay refused");
        assert_eq!(
            verify_totp(secret, "359152", 0, 59),
            Some(2),
            "next window is tolerated within skew"
        );
        assert_eq!(
            verify_totp(secret, "287082", 0, 60),
            Some(1),
            "previous window is tolerated"
        );
        assert_eq!(verify_totp(secret, "000000", 0, 59), None);
        assert_eq!(verify_totp(secret, "12345", 0, 59), None);
    }

    #[test]
    fn secrets_and_recovery_codes_are_generated_and_normalized() {
        let secret = generate_secret();
        assert_eq!(secret.len(), 32);
        assert!(base32_decode(&secret).is_some());
        let codes = generate_recovery_codes();
        assert_eq!(codes.len(), RECOVERY_COUNT);
        let mut digests = std::collections::HashSet::new();
        for code in &codes {
            assert_eq!(code.len(), RECOVERY_CHARS + 3);
            assert_eq!(normalize_recovery(code).len(), RECOVERY_CHARS);
            assert_eq!(recovery_digest(code), recovery_digest(&code.to_lowercase()));
            assert_eq!(
                recovery_digest(code),
                recovery_digest(&format!(" {} ", code.replace('-', " ")))
            );
            assert!(digests.insert(recovery_digest(code)));
        }
    }

    #[test]
    fn otpauth_uri_has_standard_parameters() {
        let uri = otpauth_uri("admin", "ABCDEF");
        assert!(uri.starts_with("otpauth://totp/HeraPanel:admin?secret=ABCDEF"));
        assert!(uri.contains("issuer=HeraPanel"));
        assert!(uri.contains("algorithm=SHA1"));
    }
}
