import React, { useState } from "react";
import { API_URL } from "../config";
import Brand from "../components/Brand";

function HomePage({ onJoin }) {
  const [username, setUsername] = useState("");
  const [roomId, setRoomId] = useState("");
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);

  const createRoom = async () => {
    setCreating(true);
    setError("");
    try {
      const response = await fetch(`${API_URL}/api/rooms`, { method: "POST" });
      if (!response.ok) throw new Error("The room could not be created. Is the backend running?");
      const room = await response.json();
      onJoin(username.trim(), room.id);
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const joinRoom = async (event) => {
    event.preventDefault();
    setError("");
    try {
      const response = await fetch(`${API_URL}/api/rooms/${encodeURIComponent(roomId.trim())}`);
      if (!response.ok) throw new Error(response.status === 404 ? "Room not found. Check the room ID." : "Unable to join this room.");
      onJoin(username.trim(), roomId.trim());
    } catch (err) {
      setError(err.message);
    }
  };

  const validName = username.trim().length > 0;
  return (
    <main className="home-shell">
      <header className="home-nav"><Brand /><span className="nav-note">Code together. Build better.</span></header>
      <section className="hero-layout">
        <div className="hero-copy">
          <div className="eyebrow"><span className="pulse-dot" /> REAL-TIME COLLABORATIVE EDITOR</div>
          <h1>Code together.<br /><em>Build better.</em></h1>
          <p className="hero-description">A shared workspace for thoughtful pairing, fast feedback, and the craft of building software.</p>
          <div className="feature-line"><span>01</span> Shared editor <i /> <span>02</span> Live presence <i /> <span>03</span> Room chat</div>
        </div>
        <div className="entry-panel">
          <div className="panel-kicker">GET STARTED</div>
          <h2>Enter the workspace</h2>
          <p className="panel-subtitle">Pick a name your collaborators will recognize.</p>
          <label className="field-label" htmlFor="username">YOUR NAME</label>
          <input id="username" className="text-field" maxLength={40} placeholder="e.g. Sam Chen" value={username} onChange={(e) => setUsername(e.target.value)} />
          <button className="primary-button create-button" disabled={!validName || creating} onClick={createRoom}>
            {creating ? "Creating room…" : "Create a new room"}<span>↗</span>
          </button>
          <div className="or-divider"><span /> OR JOIN A ROOM <span /></div>
          <form onSubmit={joinRoom}>
            <label className="field-label" htmlFor="room-id">ROOM ID</label>
            <div className="join-row"><input id="room-id" className="text-field" maxLength={40} placeholder="Paste an invite code" value={roomId} onChange={(e) => setRoomId(e.target.value)} /><button className="join-button" disabled={!validName || !roomId.trim()}>Join <span>→</span></button></div>
          </form>
          {error && <div className="error-banner" role="alert">{error}</div>}
          <div className="entry-foot"><span className="secure-mark">●</span> Your room is ready in seconds</div>
        </div>
      </section>
      <footer className="home-footer"><span>SYNCRAFT <b>·</b> CODE IN GOOD COMPANY</span><span>Made for the joy of building.</span></footer>
    </main>
  );
}


export default HomePage;
