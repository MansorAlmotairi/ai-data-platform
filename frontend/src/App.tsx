import { Route, Routes } from "react-router-dom";
import { useTranslation } from "react-i18next";
import ProjectsPage from "./pages/ProjectsPage";
import ProjectPage from "./pages/ProjectPage";
import SettingsPage from "./pages/SettingsPage";
import Shell from "./components/Shell";

export default function App() {
  const { t } = useTranslation();
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<ProjectsPage />} />
        <Route path="/projects/:id/*" element={<ProjectPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<p className="muted">{t("common.notFound")}</p>} />
      </Routes>
    </Shell>
  );
}
