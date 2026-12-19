// PlutoSetup.exe: installs Pluto in a window of its own (onboard.html) instead of a black terminal.
//
// It unpacks Pluto to a temporary folder, runs setup.ps1 out of sight, and shows how far it is. The page is served on this PC only
// (127.0.0.1, with a secret made anew each time) and shown in a small Edge or Chrome window. When everything is installed, the same
// window goes on to Pluto's first steps. Compiled by build_exe.ps1 with the C# compiler that comes with Windows (C# 5).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Pluto Setup")]
[assembly: AssemblyProduct("Pluto")]
[assembly: AssemblyDescription("Installs Pluto, your voice assistant")]
[assembly: AssemblyVersion("0.0.0.0")]
[assembly: AssemblyFileVersion("0.0.0.0")]

static class PlutoSetup
{
    const string Slot = "/*PLUTO*/{\"mode\":\"file\"}/*PLUTO*/";
    static readonly object Gate = new object();
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly Dictionary<string, object> State = new Dictionary<string, object> { { "phase", "hello" } };
    static string work, files, page, secret, url, extra = "", name = "", installDir;
    static bool startup = true, simulate;
    static string watch;
    static double watchTotal;
    static Process job;
    static volatile bool stopped;
    static DateTime lastSeen = DateTime.UtcNow;

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        installDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Pluto");
        for (int i = 0; i < args.Length; i++)  // passed on to setup.ps1: -InstallDir X, -NoShortcuts, -SkipModel, -Simulate
        {
            if (args[i] == "-Simulate") simulate = true;
            if (args[i] == "-InstallDir" && i + 1 < args.Length) installDir = Path.GetFullPath(args[i + 1]);
            extra += args[i].StartsWith("-") ? " " + args[i] : " \"" + args[i].Replace("\"", "") + "\"";
        }
        bool first;
        Mutex one = new Mutex(true, "Local\\PlutoSetup", out first);
        if (!first) { Say("Pluto Setup is already open."); return 1; }
        work = Path.Combine(Path.GetTempPath(), "Pluto-Setup-" + Secret().Substring(0, 10));
        HttpListener web = null;
        try
        {
            Unpack();
            web = Serve();
            string test = Environment.GetEnvironmentVariable("PLUTO_SETUP_TEST");  // the tests drive the page themselves: no window
            bool testing = !string.IsNullOrEmpty(test);
            if (testing) File.WriteAllText(test, url);
            new Thread(delegate() { Run(true); }) { IsBackground = true }.Start();  // what's on this PC, for the first page
            Process window = testing ? null : Show();
            DateTime opened = DateTime.UtcNow;
            bool held = true;
            while (true)
            {
                Thread.Sleep(500);
                string phase;
                bool went;
                lock (Gate) { phase = (string)State["phase"]; went = State.ContainsKey("go"); }
                if (went && held) { one.ReleaseMutex(); held = false; }  // (installed: an update may be opened while this window stays)
                // Is the window closed? Its browser has ended; or, if that gave the window to another process of its own, the page
                // has been silent (a page that isn't in view asks only once a minute).
                if (window != null && !window.HasExited) continue;
                bool ended = window != null && (window.ExitTime.ToUniversalTime() - opened).TotalSeconds > 6;
                if ((DateTime.UtcNow - lastSeen).TotalSeconds < (testing || ended ? 8 : 150)) continue;
                if (went || testing || phase == "hello" || State.ContainsKey("error")) break;
                if (MessageBox.Show("Pluto isn't installed yet. Keep going?", "Pluto Setup", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                                    MessageBoxDefaultButton.Button1, MessageBoxOptions.DefaultDesktopOnly) != DialogResult.Yes) break;
                lastSeen = opened = DateTime.UtcNow;
                window = Show();
            }
            if (held) one.ReleaseMutex();
            return 0;
        }
        catch (Exception e)
        {
            Say("Setup couldn't start: " + e.Message + "\n\nPlease download Pluto again.");
            return 1;
        }
        finally
        {
            StopJob();
            try { if (web != null) web.Abort(); } catch { }
            for (int i = 0; i < 6; i++)
            {
                try { if (Directory.Exists(work)) Directory.Delete(work, true); break; } catch { Thread.Sleep(700); }
            }
        }
    }

    static void Say(string text)
    {
        MessageBox.Show(text, "Pluto Setup", MessageBoxButtons.OK, MessageBoxIcon.Information);
    }

    static string Secret()
    {
        byte[] b = new byte[24];
        using (RandomNumberGenerator r = RandomNumberGenerator.Create()) r.GetBytes(b);
        return BitConverter.ToString(b).Replace("-", "").ToLowerInvariant();
    }

    static void Unpack()
    {
        Directory.CreateDirectory(work);
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("pluto.zip"))
        using (ZipArchive z = new ZipArchive(s)) z.ExtractToDirectory(work);
        files = Path.Combine(work, "Pluto-Setup");
        page = File.ReadAllText(Path.Combine(files, "app", "onboard.html"), Encoding.UTF8);
    }

    // ---- the window ----
    static Process Show()
    {
        string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        foreach (string exe in new[] { Path.Combine(pf86, @"Microsoft\Edge\Application\msedge.exe"), Path.Combine(pf, @"Microsoft\Edge\Application\msedge.exe"),
                                       Path.Combine(pf, @"Google\Chrome\Application\chrome.exe"), Path.Combine(pf86, @"Google\Chrome\Application\chrome.exe"),
                                       Path.Combine(local, @"Google\Chrome\Application\chrome.exe") })
        {
            if (!File.Exists(exe)) continue;
            return Process.Start(new ProcessStartInfo(exe, "--app=\"" + url + "\" --window-size=560,820 --user-data-dir=\"" + Path.Combine(work, "window") +
                "\" --no-first-run --no-default-browser-check --disable-extensions --disable-sync") { UseShellExecute = false });
        }
        Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });  // the usual browser
        return null;
    }

    // ---- what the page asks ----
    static HttpListener Serve()
    {
        Random rnd = new Random();
        secret = Secret();
        for (int i = 0; ; i++)
        {
            int port = rnd.Next(48000, 49000);
            HttpListener web = new HttpListener();
            web.Prefixes.Add("http://127.0.0.1:" + port + "/");
            try { web.Start(); }
            catch (HttpListenerException) { if (i > 30) throw; continue; }
            url = "http://127.0.0.1:" + port + "/?t=" + secret;
            new Thread(delegate()
            {
                while (web.IsListening)
                {
                    HttpListenerContext c;
                    try { c = web.GetContext(); } catch { return; }
                    ThreadPool.QueueUserWorkItem(delegate { try { Answer(c); } catch { try { c.Response.Abort(); } catch { } } });
                }
            }) { IsBackground = true }.Start();
            return web;
        }
    }

    static void Answer(HttpListenerContext c)
    {
        string path = c.Request.Url.AbsolutePath;
        bool host = c.Request.Headers["Host"] == new Uri(url).Authority;
        if (path == "/" && host && c.Request.QueryString["t"] == secret)
        {
            Send(c, 200, page.Replace(Slot, "{\"mode\":\"setup\",\"token\":\"" + secret + "\"}"), "text/html; charset=utf-8");
            return;
        }
        if (!host || c.Request.Headers["X-Pluto-Token"] != secret) { Send(c, 403, "{\"error\":\"not allowed\"}", "application/json"); return; }
        lastSeen = DateTime.UtcNow;
        if (path == "/state")
        {
            string s;
            lock (Gate)
            {
                if (watch != null && watchTotal > 0)  // a file being downloaded: how much of it is here
                {
                    try { State["pct"] = Math.Min(100, Math.Floor(100.0 * new FileInfo(watch).Length / watchTotal)); } catch { }
                }
                s = Json.Serialize(State);
            }
            Send(c, 200, s, "application/json");
            return;
        }
        if (c.Request.HttpMethod != "POST" || !(c.Request.ContentType ?? "").StartsWith("application/json"))
        {
            Send(c, 404, "{\"error\":\"unknown\"}", "application/json");
            return;
        }
        string body;
        using (StreamReader r = new StreamReader(c.Request.InputStream, Encoding.UTF8)) body = r.ReadToEnd();
        Dictionary<string, object> m = Json.Deserialize<Dictionary<string, object>>(body.Length > 4000 ? "{}" : body) ?? new Dictionary<string, object>();
        if (path == "/start")
        {
            lock (Gate)
            {
                if ((string)State["phase"] != "hello" && !State.ContainsKey("error")) { Send(c, 200, "{\"ok\":true}", "application/json"); return; }
                if (!m.ContainsKey("again"))
                {
                    name = m.ContainsKey("name") ? Convert.ToString(m["name"]).Trim() : "";
                    if (name.Length > 40) name = name.Substring(0, 40);
                    startup = !m.ContainsKey("startup") || Convert.ToString(m["startup"]).ToLowerInvariant() != "false";
                }
                Clear("install");
            }
            new Thread(delegate() { Run(false); }) { IsBackground = true }.Start();
            Send(c, 200, "{\"ok\":true}", "application/json");
            return;
        }
        if (path == "/open")
        {
            string file = m.ContainsKey("what") && Convert.ToString(m["what"]) == "license" ? Path.Combine(files, "LICENSE.txt") : Path.Combine(Path.GetTempPath(), "pluto-setup.log");
            if (File.Exists(file)) Process.Start("notepad.exe", "\"" + file + "\"");
            Send(c, 200, "{\"ok\":true}", "application/json");
            return;
        }
        Send(c, 404, "{\"error\":\"unknown\"}", "application/json");
    }

    static void Send(HttpListenerContext c, int code, string text, string type)
    {
        byte[] b = Encoding.UTF8.GetBytes(text);
        c.Response.StatusCode = code;
        c.Response.ContentType = type;
        c.Response.Headers["Cache-Control"] = "no-store";
        c.Response.Headers["X-Frame-Options"] = "DENY";
        c.Response.Headers["X-Content-Type-Options"] = "nosniff";
        c.Response.Headers["Referrer-Policy"] = "no-referrer";
        c.Response.Headers["Content-Security-Policy"] = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
        c.Response.ContentLength64 = b.Length;
        c.Response.OutputStream.Write(b, 0, b.Length);
        c.Response.Close();
    }

    static void Clear(string phase)  // (with the gate held)
    {
        foreach (string k in new[] { "step", "pct", "note", "error", "go" }) State.Remove(k);
        watch = null;
        State["phase"] = phase;
    }

    // ---- the work: setup.ps1, out of sight ----
    static void Run(bool look)
    {
        ProcessStartInfo p = new ProcessStartInfo("powershell.exe", "-NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(files, "setup.ps1") + "\" -Ui -NoLaunch" +
            (look ? " -DryRun" : startup ? "" : " -NoStartup") + extra);
        p.UseShellExecute = false;
        p.CreateNoWindow = true;
        p.RedirectStandardOutput = p.RedirectStandardError = true;
        p.StandardOutputEncoding = p.StandardErrorEncoding = new UTF8Encoding(false);
        p.WorkingDirectory = files;
        p.EnvironmentVariables["PLUTO_NAME"] = look ? "" : name;
        int code;
        try
        {
            using (Process x = new Process { StartInfo = p })
            {
                x.OutputDataReceived += delegate(object o, DataReceivedEventArgs e) { if (e.Data != null) Heard(e.Data, look); };
                x.ErrorDataReceived += delegate { };  // (it's in setup's own log)
                x.Start();
                if (!look) lock (Gate) job = x;
                x.BeginOutputReadLine();
                x.BeginErrorReadLine();
                x.WaitForExit();
                code = x.ExitCode;
                if (!look) lock (Gate) job = null;
            }
        }
        catch (Exception e) { if (!look) Failed("Setup couldn't run on this PC: " + e.Message); return; }
        if (look || stopped) return;
        bool failed;
        lock (Gate) failed = State.ContainsKey("error");
        if (code != 0 || failed) { Failed("Something stopped setup. Try again; if it stops again, show the details."); return; }
        HandOff();
    }

    static void Heard(string line, bool look)
    {
        int at = line.IndexOf("@@PLUTO ", StringComparison.Ordinal);
        if (at < 0) return;
        Dictionary<string, object> m;
        try { m = Json.Deserialize<Dictionary<string, object>>(line.Substring(at + 8)); } catch { return; }
        if (m == null) return;
        lock (Gate)
        {
            if (m.ContainsKey("info")) State["info"] = m["info"];
            if (look) return;  // (only looking: a problem shows when you press Install)
            if (m.ContainsKey("step")) { State["step"] = m["step"]; State.Remove("pct"); State.Remove("note"); watch = null; }
            if (m.ContainsKey("pct")) { State["pct"] = m["pct"]; watch = null; }
            if (m.ContainsKey("note")) State["note"] = m["note"];
            if (m.ContainsKey("watch")) { watch = Convert.ToString(m["watch"]); watchTotal = Convert.ToDouble(m["total"]); }
            if (m.ContainsKey("error")) State["error"] = m["error"];
        }
    }

    static void Failed(string why)
    {
        lock (Gate) if (!State.ContainsKey("error")) State["error"] = why;
    }

    // Installed. Pluto wakes up (about a minute), and the window goes on to its first steps.
    static void HandOff()
    {
        lock (Gate) Clear("wake");
        if (simulate) return;
        string app = Path.Combine(installDir, "app"), python = Path.Combine(installDir, "venv", "Scripts", "pythonw.exe"), note = Path.Combine(work, "go.json");
        try
        {
            if (File.Exists(note)) File.Delete(note);
            string ctl = File.Exists(Path.Combine(app, "control.py")) ? Path.Combine(app, "control.py") : Path.Combine(app, "run_control.py");
            Process.Start(new ProcessStartInfo(python, "\"" + ctl + "\" --handoff \"" + note + "\"") { UseShellExecute = false, WorkingDirectory = app });
            for (int i = 0; i < 420 && !File.Exists(note); i++) Thread.Sleep(500);
            Dictionary<string, object> m = File.Exists(note) ? Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(note)) : null;
            lock (Gate)
            {
                if (m != null && m.ContainsKey("go")) State["go"] = m["go"];
                else State["error"] = "Pluto is installed, but it didn't start. Restart the computer, then open Pluto from your desktop.";
            }
        }
        catch (Exception e) { Failed("Pluto is installed, but it didn't start: " + e.Message); }
    }

    static void StopJob()
    {
        stopped = true;
        Process x;
        lock (Gate) x = job;
        if (x == null) return;
        try
        {
            Process k = Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + x.Id) { UseShellExecute = false, CreateNoWindow = true });
            k.WaitForExit(5000);
        }
        catch { }
    }
}
