import { useEffect, useState, type FormEvent } from "react";
import { api } from "./api/client";

export function PhoneField({label = "Phone number", required, value}: {
  label?: string; required?: boolean; value?: string | null;
}) {
  return <label>{label}
    <input name="phone" type="tel" autoComplete="tel" inputMode="tel" maxLength={40}
      placeholder="+91 98765 43210" defaultValue={value ?? ""} required={required}/>
  </label>;
}

export function PhoneSettings({path = "/auth/phone", title = "Your account phone", description}: {
  path?: string; title?: string; description: string;
}) {
  const [phone, setPhone] = useState<string | null>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<{phone: string | null}>(path).then(data => {if (active) setPhone(data.phone);})
      .catch(reason => {if (active) setError(reason.message);});
    return () => {active = false;};
  }, [path]);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const phone = String(new FormData(event.currentTarget).get("phone") ?? "").trim();
    setBusy(true); setNotice(""); setError("");
    try {
      const result = await api<{phone: string | null}>(path, "PATCH", {phone: phone || null});
      setPhone(result.phone);
      setNotice(result.phone ? "Phone number saved." : "Phone number removed.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Phone number could not be saved.");
    } finally {setBusy(false);}
  }
  return <section className="card buyer-panel">
    <h2>{title}</h2><p>{description}</p>
    {phone !== undefined && <form key={phone ?? "empty"} onSubmit={save}>
      <PhoneField label={title + " number"} value={phone}/>
      <button disabled={busy}>Save phone number</button>
    </form>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}
