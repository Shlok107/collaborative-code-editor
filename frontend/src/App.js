import { useState } from "react";
import { TAB_CLIENT_ID } from "./config";
import HomePage from "./pages/HomePage";
import EditorPage from "./pages/EditorPage";
import "./App.css";

export default function App() {
  const [session, setSession] = useState(null);
  const clientId = TAB_CLIENT_ID;
  const join = (username, roomId) => setSession({ username, roomId });
  return session ? <EditorPage key={session.roomId} roomId={session.roomId} username={session.username} clientId={clientId} onLeave={() => setSession(null)} /> : <HomePage onJoin={join} />;
}
