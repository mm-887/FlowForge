import { Navigate, Route, Routes } from "react-router";
import EditorPage from "./editor/EditorPage";
import HistoryPage from "./history/HistoryPage";
import RunDetailPage from "./history/RunDetailPage";

// The BrowserRouter lives in main.tsx.
export default function App() {
  return (
    <Routes>
      <Route path="/" element={<EditorPage />} />
      <Route path="/history" element={<HistoryPage />} />
      <Route path="/history/:runId" element={<RunDetailPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
