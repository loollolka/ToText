using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace ToText
{
    enum LibraryState { Ready, Missing, Interrupted, Outdated, Broken }

    /// <summary>What is installed in the folder "venv". Written down in libraries.txt next to it.</summary>
    sealed class Libraries
    {
        public const string Cpu = "cpu", Nvidia = "nvidia";

        // Version 0.1 wrote no libraries.txt. This is its list of libraries, see LockId.
        const string FirstVersion = "5c2a1954f6b08b71";

        public LibraryState State;
        public string Variant; // cpu or nvidia; null if nothing is installed
        public string Reason; // for Broken

        static string FileName { get { return Path.Combine(Folders.Data, "libraries.txt"); } }

        public static Libraries Check()
        {
            var found = new Libraries { State = LibraryState.Missing };
            Dictionary<string, string> saved = Read();
            string id = null, state = null;
            if (saved != null)
            {
                saved.TryGetValue("variant", out found.Variant);
                saved.TryGetValue("id", out id);
                saved.TryGetValue("state", out state);
            }
            if (state == "installing")
            {
                found.State = LibraryState.Interrupted;
                return found;
            }
            if (!Present(Folders.PythonW) || !BasePythonExists())
                return found;
            if (saved == null)
            {
                foreach (string name in new[] { "PySide6", "faster_whisper", "yt_dlp" })
                    if (!Directory.Exists(Path.Combine(Folders.SitePackages, name)))
                        return found;
                id = FirstVersion;
                found.Variant = Directory.Exists(Path.Combine(Folders.SitePackages, "nvidia")) ? Nvidia : Cpu;
            }
            found.State = id == LockId() ? LibraryState.Ready : LibraryState.Outdated;
            return found;
        }

        public static void Save(string variant, string state)
        {
            Directory.CreateDirectory(Folders.Data);
            File.WriteAllText(FileName,
                "variant=" + variant + "\r\nstate=" + state + "\r\nid=" + LockId() + "\r\n", new UTF8Encoding(false));
        }

        /// <summary>The file as it is now; null if there is none. See Restore.</summary>
        public static string Remember()
        {
            return File.Exists(FileName) ? File.ReadAllText(FileName, Encoding.UTF8) : null;
        }

        public static void Restore(string text)
        {
            if (text == null)
                File.Delete(FileName);
            else
                File.WriteAllText(FileName, text, new UTF8Encoding(false));
        }

        static Dictionary<string, string> Read()
        {
            try
            {
                if (!File.Exists(FileName))
                    return null;
                var values = new Dictionary<string, string>();
                foreach (string line in File.ReadAllLines(FileName, Encoding.UTF8))
                {
                    int at = line.IndexOf('=');
                    if (at > 0)
                        values[line.Substring(0, at).Trim()] = line.Substring(at + 1).Trim();
                }
                return values;
            }
            catch (IOException)
            {
                return null;
            }
        }

        // The program itself, and the video downloader: that one is updated from the menu of the program.
        static readonly List<string> NotCounted = new List<string> { "totext", "vtekst", "yt-dlp", "yt-dlp-ejs" };

        /// <summary>A short name for the list "library version" in uv.lock. It changes only when
        /// a new version of the program needs other libraries.</summary>
        public static string LockId()
        {
            var list = new StringBuilder();
            string name = null;
            foreach (string line in File.ReadAllLines(Path.Combine(Folders.Program, "uv.lock"), Encoding.UTF8))
            {
                Match found = Regex.Match(line, "^(name|version) = \"(.+)\"");
                if (!found.Success)
                    continue;
                if (found.Groups[1].Value == "name")
                    name = found.Groups[2].Value;
                else if (name != null)
                {
                    if (!NotCounted.Contains(name))
                        list.Append(name).Append(' ').Append(found.Groups[2].Value).Append('\n');
                    name = null;
                }
            }
            return Hash.Short(list.ToString());
        }

        /// <summary>The check for a file is wrong for a moment now and then (antivirus), so "no" is asked again.</summary>
        static bool Present(string path)
        {
            for (int attempt = 0; attempt < 4; attempt++)
            {
                if (File.Exists(path))
                    return true;
                if (!Directory.Exists(Path.GetDirectoryName(path)))
                    return false;
                Thread.Sleep(250);
            }
            return false;
        }

        /// <summary>The environment uses a Python that lies elsewhere. If somebody deleted that one, nothing starts.</summary>
        static bool BasePythonExists()
        {
            try
            {
                foreach (string line in File.ReadAllLines(Path.Combine(Folders.Venv, "pyvenv.cfg"), Encoding.UTF8))
                {
                    Match home = Regex.Match(line, @"^\s*home\s*=\s*(.+?)\s*$");
                    if (home.Success)
                        return File.Exists(Path.Combine(home.Groups[1].Value, "python.exe"));
                }
            }
            catch (IOException)
            {
            }
            return true;
        }
    }

    static class Hash
    {
        public static string Of(Stream stream)
        {
            using (var sha = new SHA256CryptoServiceProvider())
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }

        public static string Short(string text)
        {
            using (var stream = new MemoryStream(Encoding.UTF8.GetBytes(text)))
                return Of(stream).Substring(0, 16);
        }
    }

    /// <summary>The message is already written for the user.</summary>
    sealed class InstallException : Exception
    {
        public InstallException(string message) : base(message) { }
    }

    /// <summary>The graphics card, as far as the libraries care about it.</summary>
    sealed class GraphicsCard
    {
        // CUDA 12 needs this driver on Windows; the cards of the RTX 50 series need the second one.
        static readonly Version MinDriver = new Version(528, 33), MinDriverNew = new Version(570, 65);
        // cuDNN 9.28 supports the compute capability 7.5 and newer: GTX 16, RTX 20 and later.
        static readonly Version MinCapability = new Version(7, 5), NewCapability = new Version(10, 0);
        const int MinMemory = 2900; // MB; a smaller card has no room for even the small model

        public string Name = "", Problem;
        public double MemoryBytes;
        public bool Usable { get { return Problem == null; } }

        public static GraphicsCard Find()
        {
            var card = new GraphicsCard();
            string exe = Path.Combine(Environment.SystemDirectory, "nvidia-smi.exe");
            string answer = File.Exists(exe)
                ? Run.Capture(exe, "--query-gpu=name,driver_version,memory.total,compute_cap --format=csv,noheader,nounits", 8000)
                : null;
            string[] parts = (answer ?? "").Split('\n')[0].Split(',');
            if (parts.Length < 4)
            {
                card.Problem = Loc.T("На этом ПК нет видеокарты NVIDIA с рабочим драйвером.",
                                     "This PC has no NVIDIA card with a working driver.");
                return card;
            }
            card.Name = parts[0].Trim();
            Version driver, capability;
            int memory;
            int.TryParse(parts[2].Trim(), out memory);
            card.MemoryBytes = memory * 1048576.0;
            bool known = Version.TryParse(parts[3].Trim(), out capability);
            if (known && capability < MinCapability)
                card.Problem = card.Name + Loc.T(": слишком старая. Нужна GeForce GTX 16, RTX 20 или новее.",
                                                 ": too old. A GeForce GTX 16, RTX 20 or newer card is needed.");
            else if (memory > 0 && memory < MinMemory)
                card.Problem = card.Name + Loc.T(": мало видеопамяти, нужно хотя бы 3 ГБ.",
                                                 ": not enough video memory, at least 3 GB is needed.");
            else if (Version.TryParse(parts[1].Trim(), out driver))
            {
                Version needed = known && capability >= NewCapability ? MinDriverNew : MinDriver;
                if (driver < needed)
                    card.Problem = string.Format(
                        Loc.T("{0}: драйвер {1} слишком старый. Поставьте с nvidia.com версию {2} или новее и откройте ToText снова.",
                              "{0}: the driver {1} is too old. Install version {2} or newer from nvidia.com and open ToText again."),
                        card.Name, driver, needed);
            }
            return card;
        }
    }

    /// <summary>Downloads uv (the installer of Python libraries), and with it Python and everything from uv.lock.
    /// All of it goes into the data folder, nothing is written to the registry or to PATH.</summary>
    sealed class Installer
    {
        const string UvVersion = "0.13.7";
        const string UvUrl = "https://github.com/astral-sh/uv/releases/download/" + UvVersion + "/uv-x86_64-pc-windows-msvc.zip";
        const string UvSha256 = "0cdc5b38fe5a8168ed6a25814f5ba43c21d313dd3187314fccb37b7cec46e021";
        static readonly Version MinUv = new Version(0, 13); // an older one does not know all the options below
        const string PythonVersion = "3.14";

        // Sizes for uv.lock of this version, in bytes: the download, and what stays on the disk (with Python).
        public const double CpuDownload = 340e6, NvidiaDownload = 1.67e9;
        public const double CpuDisk = 0.95e9, NvidiaDisk = 3.0e9;

        readonly CancellationTokenSource cancel = new CancellationTokenSource();
        string uv;
        bool ownCache;
        bool touched; // the installed libraries have been changed; until then a stopped installation leaves them as they were

        /// <summary>What is being done, a detail, and how much of it is ready (0 to 1).</summary>
        public event Action<string, string, double> Progress;

        public static double Download(string variant) { return variant == Libraries.Nvidia ? NvidiaDownload : CpuDownload; }
        public static double Disk(string variant) { return variant == Libraries.Nvidia ? NvidiaDisk : CpuDisk; }

        static string UvFolder { get { return Path.Combine(Folders.Data, "uv"); } }
        static string OwnCache { get { return Path.Combine(Folders.Data, "uv-cache"); } }

        public void Cancel() { cancel.Cancel(); }

        void Report(string text, string detail, double value)
        {
            Action<string, string, double> handler = Progress;
            if (handler != null)
                handler(text, detail, value);
        }

        /// <summary>Works for minutes: call it on a background thread.</summary>
        public void Run(string variant, bool again)
        {
            string before = Libraries.Remember();
            bool ready = false;
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Folders.Log));
                Log("---- ToText, " + variant + (again ? ", again" : ""));
                CheckWindows();
                CheckSpace(variant);
                Libraries.Save(variant, "installing");
                uv = FindUv() ?? DownloadUv();
                Sync(variant, again);
                CheckLibraries();
                Libraries.Save(variant, "ready");
                ready = true;
                CleanUp();
                Log("done");
            }
            catch (InstallException error)
            {
                Log("failed: " + error.Message);
                throw;
            }
            catch (OperationCanceledException)
            {
                Log("cancelled");
                throw;
            }
            catch (WebException error)
            {
                // Windows translates the messages of these errors, so they are told apart by their kind.
                Log("failed: " + error);
                bool secure = error.Status == WebExceptionStatus.TrustFailure || error.Status == WebExceptionStatus.SecureChannelFailure;
                throw new InstallException(secure ? NoSecureConnection() : NoDownload());
            }
            catch (Exception error)
            {
                Log("failed: " + error);
                int code = error.HResult & 0xFFFF;
                throw new InstallException(Explain(error.Message + (code == 112 || code == 32 || code == 5 ? " (os error " + code + ")" : "")));
            }
            finally
            {
                if (!ready && !touched)
                    Libraries.Restore(before);
            }
        }

        [DllImport("kernel32.dll")]
        static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);

        static void CheckWindows()
        {
            ushort own, machine = 0;
            try
            {
                IsWow64Process2(new IntPtr(-1), out own, out machine);
            }
            catch (EntryPointNotFoundException)
            {
                // An old Windows 10, see below.
            }
            if (machine == 0xAA64)
                throw new InstallException(Loc.T(
                    "Программа работает только на ПК с процессором Intel или AMD, а здесь ARM.",
                    "The program works only on PCs with an Intel or AMD processor, this one has ARM."));
            int build = WindowsBuild();
            if (build > 0 && build < 17763)
                throw new InstallException(Loc.T(
                    "Нужна Windows 10 версии 1809 или новее, а здесь более старая.",
                    "Windows 10 version 1809 or newer is needed, this one is older."));
        }

        static int WindowsBuild()
        {
            using (var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
            {
                int build;
                return key != null && int.TryParse(key.GetValue("CurrentBuildNumber") as string, out build) ? build : 0;
            }
        }

        static void CheckSpace(string variant)
        {
            double free = FreeSpace(), needed = Disk(variant) + 0.5e9;
            if (free >= 0 && free < needed)
                throw new InstallException(string.Format(
                    Loc.T("Не хватает места на диске {0}: нужно {1}, свободно {2}.",
                          "Not enough space on drive {0}: {1} is needed, {2} is free."),
                    Path.GetPathRoot(Folders.Data).TrimEnd('\\'), Loc.Gigabytes(needed), Loc.Gigabytes(free)));
        }

        /// <summary>Bytes, or -1 if it cannot be found out (a network folder).</summary>
        public static double FreeSpace()
        {
            try
            {
                return new DriveInfo(Path.GetPathRoot(Folders.Data)).AvailableFreeSpace;
            }
            catch (Exception)
            {
                return -1;
            }
        }

        string FindUv()
        {
            string own = Path.Combine(UvFolder, "uv.exe");
            if (GoodUv(own))
            {
                ownCache = true;
                return own;
            }
            foreach (string folder in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
            {
                string candidate;
                try
                {
                    candidate = Path.Combine(folder.Trim().Trim('"'), "uv.exe");
                }
                catch (ArgumentException)
                {
                    continue;
                }
                if (GoodUv(candidate))
                    return candidate; // it keeps its own cache, other projects use it too
            }
            return null;
        }

        static bool GoodUv(string exe)
        {
            if (!Path.IsPathRooted(exe) || !File.Exists(exe))
                return false;
            Match found = Regex.Match(ToText.Run.Capture(exe, "--version", 15000) ?? "", @"^uv (\d+\.\d+(\.\d+)?)");
            Version version;
            return found.Success && Version.TryParse(found.Groups[1].Value, out version) && version >= MinUv;
        }

        string DownloadUv()
        {
            Report(Loc.T("Скачиваю установщик библиотек", "Downloading the installer of the libraries"), "uv " + UvVersion, 0);
            Log("downloading " + UvUrl);
            Directory.CreateDirectory(UvFolder);
            string zip = Path.Combine(UvFolder, "uv.zip.part"), exe = Path.Combine(UvFolder, "uv.exe");
            var request = (HttpWebRequest)WebRequest.Create(UvUrl);
            request.UserAgent = "ToText";
            request.Timeout = request.ReadWriteTimeout = 60000;
            if (request.Proxy != null)
                request.Proxy.Credentials = CredentialCache.DefaultCredentials;
            using (var response = request.GetResponse())
            using (Stream from = response.GetResponseStream())
            using (var to = new FileStream(zip, FileMode.Create))
            {
                var buffer = new byte[65536];
                long done = 0;
                while (true)
                {
                    int read;
                    try
                    {
                        read = from.Read(buffer, 0, buffer.Length);
                    }
                    catch (IOException error)
                    {
                        throw new WebException(error.Message, error, WebExceptionStatus.ReceiveFailure, null);
                    }
                    if (read == 0)
                        break;
                    cancel.Token.ThrowIfCancellationRequested();
                    to.Write(buffer, 0, read);
                    done += read;
                    Report(Loc.T("Скачиваю установщик библиотек", "Downloading the installer of the libraries"),
                        "uv " + UvVersion, 0.03 * done / Math.Max(1, response.ContentLength));
                }
            }
            string sum;
            using (var stream = File.OpenRead(zip))
                sum = Hash.Of(stream);
            if (sum != UvSha256)
            {
                File.Delete(zip);
                Log("SHA-256 is " + sum + ", expected " + UvSha256);
                throw new InstallException(Loc.T(
                    "Скачанный файл не совпал с оригиналом (SHA-256), поэтому он удалён. Попробуйте позже или через другую сеть.",
                    "The downloaded file is not the original one (SHA-256), so it was deleted. Try again later or on another network."));
            }
            using (ZipArchive archive = ZipFile.OpenRead(zip))
                archive.GetEntry("uv.exe").ExtractToFile(exe, true);
            File.Delete(zip);
            ownCache = true;
            return exe;
        }

        void Sync(string variant, bool again)
        {
            string python = " --managed-python --python " + PythonVersion;
            if (again && Directory.Exists(Folders.Venv)) // damaged files are not noticed otherwise
            {
                touched = true;
                RunUv("venv --clear" + python + " " + CommandLine.Quote(Folders.Venv), variant, false);
            }
            RunUv("sync --frozen --no-dev" + python + " --project " + CommandLine.Quote(Folders.Program)
                + (variant == Libraries.Nvidia ? " --extra nvidia" : ""), variant, true);
        }

        void RunUv(string arguments, string variant, bool progress)
        {
            Log("uv " + arguments);
            var info = new ProcessStartInfo(uv, arguments) { WorkingDirectory = Folders.Data };
            var environment = info.EnvironmentVariables;
            var keep = new List<string> { "UV_CACHE_DIR", "UV_HTTP_TIMEOUT", "UV_PYTHON_INSTALL_MIRROR" };
            foreach (string name in new List<string>(Names(environment)))
                if ((name.StartsWith("UV_", StringComparison.OrdinalIgnoreCase) && !keep.Contains(name.ToUpperInvariant()))
                    || name.StartsWith("PYTHON", StringComparison.OrdinalIgnoreCase)
                    || name.Equals("VIRTUAL_ENV", StringComparison.OrdinalIgnoreCase))
                    environment.Remove(name);
            environment["UV_PROJECT_ENVIRONMENT"] = Folders.Venv;
            environment["UV_PYTHON_INSTALL_DIR"] = Path.Combine(Folders.Data, "python");
            environment["UV_PYTHON_INSTALL_REGISTRY"] = "0"; // nothing outside of the data folder
            environment["UV_PYTHON_INSTALL_BIN"] = "0";
            environment["UV_NO_CONFIG"] = "1";
            environment["UV_SYSTEM_CERTS"] = "1"; // certificates of Windows: works behind an antivirus or an office proxy
            environment["NO_COLOR"] = "1";
            if (!environment.ContainsKey("UV_HTTP_TIMEOUT"))
                environment["UV_HTTP_TIMEOUT"] = "120";
            if (ownCache && !environment.ContainsKey("UV_CACHE_DIR"))
                environment["UV_CACHE_DIR"] = OwnCache;
            else
                ownCache = false;

            var lines = new List<string>();
            double total = Disk(variant);
            string detail = "";
            double writtenBytes = 0;
            int code = ToText.Run.Watch(info, cancel.Token,
                delegate(string line)
                {
                    Log(line);
                    lines.Add(line);
                    Match loading = Regex.Match(line, @"^\s*Downloading (\S+)");
                    if (loading.Success)
                        detail = loading.Groups[1].Value;
                    if (Regex.IsMatch(line, @"^\s*(Prepared|Uninstalled|Installed) \d"))
                        touched = true;
                },
                delegate(double written)
                {
                    writtenBytes = written;
                    if (progress)
                        Report(Loc.T("Скачиваю и распаковываю библиотеки", "Downloading and unpacking the libraries"), detail,
                            0.03 + 0.9 * Math.Min(1, written / total));
                });
            Log("exit code " + code + ", " + (writtenBytes / 1e6).ToString("F0") + " MB written");
            lines.RemoveAll(line => Regex.IsMatch(line, @"^\s*(\+|-|Downloading|Downloaded|Using|Creating|Prepared|Installed|Uninstalled) "));
            if (code != 0)
                throw new InstallException(Explain(string.Join("\n", lines)));
        }

        static IEnumerable<string> Names(System.Collections.Specialized.StringDictionary environment)
        {
            foreach (string name in environment.Keys)
                yield return name;
        }

        void CheckLibraries()
        {
            Report(Loc.T("Проверяю, что всё запускается", "Checking that everything starts"),
                Loc.T("до минуты", "up to a minute"), 0.95);
            string wrong = TryLibraries(cancel.Token);
            if (wrong != null)
                throw new InstallException(Loc.T("Библиотеки установлены, но не запускаются: ", "The libraries are installed but do not start: ") + wrong);
        }

        /// <summary>Loads every library once: the window has no console, so an error there would stay unseen.
        /// Null if all of them work.</summary>
        static string TryLibraries(CancellationToken cancel)
        {
            var info = new ProcessStartInfo(Folders.Python,
                "-E -X utf8 " + CommandLine.Quote(Path.Combine(Folders.Program, "run.pyw")) + " --check")
            { WorkingDirectory = Folders.Program };
            string last = null;
            int code = ToText.Run.Watch(info, cancel, delegate(string line) { Log(line); last = line; }, null);
            return code == 0 ? null : last ?? "python.exe: " + code;
        }

        /// <summary>For a program that did not start.</summary>
        public static string WhatIsWrong()
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Folders.Log));
                Log("---- the program did not start");
                return TryLibraries(CancellationToken.None);
            }
            catch (Exception error)
            {
                Log(error.ToString());
                return error.Message;
            }
        }

        /// <summary>The files are in place, so the copy that uv keeps for itself can go: it is as big again.</summary>
        void CleanUp()
        {
            if (!ownCache || !Directory.Exists(OwnCache))
                return;
            var info = new ProcessStartInfo(uv, "cache clean --no-config") { WorkingDirectory = Folders.Data };
            info.EnvironmentVariables["UV_CACHE_DIR"] = OwnCache;
            try
            {
                ToText.Run.Watch(info, cancel.Token, Log, null);
                Directory.Delete(OwnCache, true);
            }
            catch (IOException)
            {
            }
            catch (UnauthorizedAccessException)
            {
            }
        }

        static string NoSecureConnection()
        {
            return Loc.T("Не получилось защищённое соединение: его подменяет антивирус, VPN или рабочая сеть. Попробуйте другую сеть.",
                         "No secure connection: an antivirus, a VPN or an office network replaces it. Try another network.");
        }

        static string NoDownload()
        {
            return Loc.T("Не удалось скачать. Проверьте интернет и попробуйте ещё раз: скачанное не пропадёт. Нужны сайты github.com и pypi.org.",
                         "The download failed. Check the internet connection and try again: what is downloaded is kept. The sites github.com and pypi.org are needed.");
        }

        /// <summary>uv writes in English on every Windows, and it adds the number of the system error.</summary>
        static string Explain(string output)
        {
            string text = output.ToLowerInvariant();
            if (Has(text, "os error 112", "no space left", "not enough space"))
                return Loc.T("Кончилось место на диске. Освободите его и попробуйте ещё раз.",
                             "The disk is full. Free some space and try again.");
            if (Has(text, "os error 5)", "os error 32)", "access is denied", "being used by another process"))
                return Loc.T("Файлы библиотек заняты. Закройте ToText и попробуйте ещё раз. Если не поможет, их может держать антивирус.",
                             "The files of the libraries are in use. Close ToText and try again. If that does not help, an antivirus may be holding them.");
            if (Has(text, "certificate", "tls", "ssl"))
                return NoSecureConnection();
            if (Has(text, "failed to download", "failed to fetch", "error sending request", "dns error", "connect", "timed out", "timeout",
                    "network", "request failed", "http status"))
                return NoDownload();
            string[] lines = output.Trim().Split('\n');
            string last = lines[lines.Length - 1].Trim();
            return Loc.T("Установка прервалась: ", "The installation stopped: ") + (last.Length > 200 ? last.Substring(0, 200) + "…" : last);
        }

        static bool Has(string text, params string[] parts)
        {
            foreach (string part in parts)
                if (text.Contains(part))
                    return true;
            return false;
        }

        static readonly object logLock = new object();

        static void Log(string line)
        {
            lock (logLock)
            {
                try
                {
                    File.AppendAllText(Folders.Log, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + "\r\n", new UTF8Encoding(false));
                }
                catch (IOException)
                {
                }
            }
        }
    }

    /// <summary>Starts console programs without a window.</summary>
    static class Run
    {
        [StructLayout(LayoutKind.Sequential)]
        struct IoCounters
        {
            public ulong ReadOperations, WriteOperations, OtherOperations, ReadBytes, WriteBytes, OtherBytes;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct ExtendedLimits
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
            public IoCounters Io;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        const int ExtendedLimitInformation = 9;
        const uint KillOnClose = 0x2000;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetProcessIoCounters(IntPtr process, out IoCounters counters);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll")]
        static extern bool SetInformationJobObject(IntPtr job, int kind, ref ExtendedLimits limits, int length);
        [DllImport("kernel32.dll")]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr handle);

        /// <summary>The output of a short command, or null if it did not work.</summary>
        public static string Capture(string exe, string arguments, int timeout)
        {
            try
            {
                var info = new ProcessStartInfo(exe, arguments)
                {
                    UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
                    WorkingDirectory = Environment.SystemDirectory,
                };
                using (Process process = Process.Start(info))
                {
                    var output = process.StandardOutput.ReadToEndAsync();
                    if (!process.WaitForExit(timeout))
                    {
                        process.Kill();
                        return null;
                    }
                    return process.ExitCode == 0 && output.Wait(2000) ? output.Result : null;
                }
            }
            catch (Exception)
            {
                return null;
            }
        }

        /// <summary>Runs a long command. Every line of its output goes to "line", the number of bytes
        /// it has written to the disk goes to "written". The process never outlives this one.</summary>
        public static int Watch(ProcessStartInfo info, CancellationToken cancel, Action<string> line, Action<double> written)
        {
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = info.RedirectStandardError = true;
            info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
            IntPtr job = CreateJobObject(IntPtr.Zero, null);
            try
            {
                var limits = new ExtendedLimits { LimitFlags = KillOnClose };
                SetInformationJobObject(job, ExtendedLimitInformation, ref limits, Marshal.SizeOf(typeof(ExtendedLimits)));
                using (var process = new Process { StartInfo = info })
                {
                    var gate = new object();
                    DataReceivedEventHandler received = delegate(object sender, DataReceivedEventArgs e)
                    {
                        if (string.IsNullOrWhiteSpace(e.Data))
                            return;
                        lock (gate)
                            line(e.Data.TrimEnd());
                    };
                    process.OutputDataReceived += received;
                    process.ErrorDataReceived += received;
                    process.Start();
                    AssignProcessToJobObject(job, process.Handle);
                    process.BeginOutputReadLine();
                    process.BeginErrorReadLine();
                    while (!process.WaitForExit(400))
                    {
                        if (cancel.IsCancellationRequested)
                        {
                            CloseHandle(job); // ends the process and everything it has started
                            job = IntPtr.Zero;
                            process.WaitForExit(10000);
                            cancel.ThrowIfCancellationRequested();
                        }
                        IoCounters counters;
                        if (written != null && GetProcessIoCounters(process.Handle, out counters))
                            written(counters.WriteBytes);
                    }
                    process.WaitForExit(); // the rest of the output
                    return process.ExitCode;
                }
            }
            finally
            {
                if (job != IntPtr.Zero)
                    CloseHandle(job);
            }
        }
    }
}
