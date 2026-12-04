import { SignIn, SignUp } from "@clerk/react";
import "./auth.css";

/** Clerk's prebuilt forms, centred. `routing="path"` lets Clerk own /sign-in/* sub-steps. */
export function SignInPage() {
  return (
    <div className="auth-page">
      <SignIn routing="path" path="/sign-in" signUpUrl="/sign-up" />
    </div>
  );
}

export function SignUpPage() {
  return (
    <div className="auth-page">
      <SignUp routing="path" path="/sign-up" signInUrl="/sign-in" />
    </div>
  );
}
