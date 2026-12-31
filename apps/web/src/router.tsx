import { createBrowserRouter } from "react-router";
import { Contained, Layout } from "@/components/layout";
import { CheckPage } from "@/pages/check-page";
import { RunPage } from "@/pages/run-page";
import { ResultPage } from "@/pages/result-page";
import { LibraryPage } from "@/pages/library-page";

export const router = createBrowserRouter([
  {
    element: <Layout />,
    children: [
      { path: "/", element: <CheckPage /> },
      {
        element: <Contained />,
        children: [
          { path: "/runs/:runId", element: <RunPage /> },
          { path: "/runs/:runId/result", element: <ResultPage /> },
          { path: "/library", element: <LibraryPage /> },
          { path: "*", element: <p className="text-[var(--soft)]">Không có trang này.</p> },
        ],
      },
    ],
  },
]);
