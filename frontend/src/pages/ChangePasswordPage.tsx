import { useNavigate } from "react-router";
import { useAuth } from "../auth/AuthContext";
import { ThemeToggle } from "../components/Layout";
import { Alert, Button } from "../components/ui";
import PasswordForm from "./PasswordForm";

/** Erzwungener Passwortwechsel nach Startpasswort oder Zurücksetzen. */
export default function ChangePasswordPage() {
  const { refresh, logout } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 px-4 py-10">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Passwort festlegen</h1>
        <ThemeToggle />
      </div>
      <Alert kind="info">
        Sie haben sich mit einem Startpasswort angemeldet. Bitte legen Sie jetzt ein eigenes
        Passwort fest.
      </Alert>
      <PasswordForm
        onDone={async () => {
          await refresh();
          navigate("/", { replace: true });
        }}
      />
      <Button
        variant="ghost"
        onClick={async () => {
          await logout();
          navigate("/login", { replace: true });
        }}
      >
        Abmelden
      </Button>
    </div>
  );
}
