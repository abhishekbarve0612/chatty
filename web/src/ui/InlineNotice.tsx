import type { Notice } from "../useConversation";
import { Button } from "./Button";

export function InlineNotice({ notice, onReconnect }: { notice: Notice | null; onReconnect: () => void }) {
  if (!notice) return null;
  return <div className="notice notice-error" role="alert"><p>{notice.message}</p>{notice.reconnect && <Button type="button" variant="outline" onClick={onReconnect}>Reconnect</Button>}</div>;
}
