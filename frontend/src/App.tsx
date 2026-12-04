import { Navigate, Route, Routes } from "react-router";
import { SignInPage, SignUpPage } from "./auth/AuthPages";
import RequireAuth from "./auth/RequireAuth";
import EditorPage from "./editor/EditorPage";
import HistoryPage from "./history/HistoryPage";
import RunDetailPage from "./history/RunDetailPage";

// The BrowserRouter and the AuthProvider live in main.tsx.
export default function App() {
  return (
    <Routes>
      {/* public: Clerk's forms. The "/*" lets Clerk use sub-paths like /sign-in/factor-one */}
      <Route path="/sign-in/*" element={<SignInPage />} />
      <Route path="/sign-up/*" element={<SignUpPage />} />

      {/* signed-in only */}
      <Route path="/" element={<RequireAuth><EditorPage /></RequireAuth>} />
      <Route path="/history" element={<RequireAuth><HistoryPage /></RequireAuth>} />
      <Route path="/history/:runId" element={<RequireAuth><RunDetailPage /></RequireAuth>} />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
