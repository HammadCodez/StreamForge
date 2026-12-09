import { NotFound } from "@/components/ui";

// S91 for any path the export does not contain (served by Nginx as /404.html)
export default function NotFoundPage() {
  return <NotFound />;
}
