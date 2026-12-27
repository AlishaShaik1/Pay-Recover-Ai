import { useEffect, useState } from "react";
import { ApiError, api } from "./api/client";

export function usePaymentUpdates(path?: string) {
  const [version, setVersion] = useState("");
  useEffect(() => {
    if (!path) return;
    let active = true;
    let retry: number;
    let reader: ReadableStreamDefaultReader<string> | undefined;
    async function connect() {
      try {
        const response = await api<Response>(path!);
        if (!response.body) return;
        const stream = response.body.pipeThrough(new TextDecoderStream()).getReader();
        if (!active) {await stream.cancel(); return;}
        reader = stream;
        let pending = "";
        while (active) {
          const {done, value} = await stream.read();
          if (done || !active) break;
          pending += value;
          const frames = pending.split("\n\n");
          pending = frames.pop() ?? "";
          for (const frame of frames) {
            if (frame.startsWith("data: ")) setVersion(frame.slice(6));
          }
        }
      } catch (error) {
        if (error instanceof ApiError && [401, 403, 404].includes(error.status)) return;
      } finally {
        reader?.releaseLock();
        reader = undefined;
      }
      if (active) retry = window.setTimeout(() => void connect(), 1500);
    }
    void connect();
    return () => {
      active = false;
      window.clearTimeout(retry);
      void reader?.cancel().catch(() => {});
    };
  }, [path]);
  return version;
}
