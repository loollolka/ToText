// ToText.exe: the small starter that lies next to the program. The program itself is written in Python.
// The first start offers to download Python and the libraries (Installer.cs, SetupForm.cs),
// after that it only opens the window and passes files on to it.
//
// build.cmd compiles it with the C# compiler that is a part of Windows, so the code keeps to C# 5.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.Versioning;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("ToText")]
[assembly: AssemblyProduct("ToText")]
[assembly: AssemblyDescription("Audio, video, links and documents into text")]
[assembly: TargetFramework(".NETFramework,Version=v4.6.2")]
// The version comes from pyproject.toml, see build.cmd.

namespace ToText
{
    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            // Windows 10 without later updates would start with an old protocol that GitHub refuses.
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string shots = null, install = null;
            bool setup = false;
            var passed = new List<string>();
            for (int i = 0; i < args.Length; i++)
            {
                string arg = args[i];
                if (arg == "--shots" && i + 1 < args.Length) shots = args[++i];
                else if (arg.StartsWith("--shots=")) shots = arg.Substring(8);
                else if (arg.StartsWith("--lang=")) Loc.Use(arg.Substring(7));
                else if (arg.StartsWith("--install=")) install = arg.Substring(10);
                else if (arg == "--setup") setup = true;
                else passed.Add(arg);
            }

            bool insideZip;
            Folders.Program = Folders.FindProgram(out insideZip);
            if (Folders.Program == null)
                return NotFound(insideZip);
            if (shots != null)
                return Shots.Make(shots);
            if (install != null)
                return InstallWithoutWindow(install);

            Libraries libraries = Libraries.Check();
            while (true)
            {
                if ((setup || libraries.State != LibraryState.Ready) && !ShowSetup(libraries, setup, passed))
                    return 1;
                if (Start(passed))
                    return 0;
                libraries = Libraries.Check();
                libraries.State = LibraryState.Broken;
                libraries.Reason = Installer.WhatIsWrong();
                setup = false;
            }
        }

        /// <summary>False if the window was closed without an installation.</summary>
        static bool ShowSetup(Libraries libraries, bool asked, List<string> passed)
        {
            // Explorer starts one copy of this program for every selected file.
            bool first;
            using (new Mutex(true, "Local\\ToText-setup-" + Hash.Short(Folders.Data.ToLowerInvariant()), out first))
            {
                if (!first)
                    return false;
                Ui.Load();
                using (var form = new SetupForm(libraries, asked))
                {
                    Application.Run(form);
                    if (form.Finished && form.ExplorerMenu)
                        passed.Insert(0, "--explorer-menu");
                    return form.Finished;
                }
            }
        }

        static int NotFound(bool insideZip)
        {
            Ui.Load();
            Application.Run(new SetupForm(
                insideZip ? Loc.T("Сначала распакуйте архив", "Unpack the archive first")
                          : Loc.T("Не хватает файлов программы", "Files of the program are missing"),
                insideZip
                    ? Loc.T("Щёлкните по архиву правой кнопкой и выберите «Извлечь все». Потом запустите ToText.exe из распакованной папки.",
                            "Right-click it and choose Extract All. Then start ToText.exe from the unpacked folder.")
                    : Loc.T("Рядом с ToText.exe должны лежать остальные файлы из архива. Распакуйте его целиком и запустите ToText.exe оттуда.",
                            "The other files of the archive have to be next to ToText.exe. Unpack all of it and start ToText.exe from there.")));
            return 1;
        }

        /// <summary>Opens the window of the program and makes sure that it did open.</summary>
        static bool Start(List<string> passed)
        {
            string marker = Path.Combine(Folders.Data, "program_folder.txt"); // written when the window is open
            DateTime before = File.Exists(marker) ? File.GetLastWriteTimeUtc(marker) : DateTime.MinValue;
            string script = Path.Combine(Folders.Program, "run.pyw");
            try
            {
                var info = new ProcessStartInfo(Folders.PythonW, "-E " + CommandLine.Quote(script) + CommandLine.Join(passed))
                {
                    WorkingDirectory = Folders.Program,
                    UseShellExecute = false,
                };
                using (Process process = Process.Start(info))
                {
                    var clock = Stopwatch.StartNew();
                    while (clock.Elapsed.TotalSeconds < 60)
                    {
                        if (process.WaitForExit(200))
                            return process.ExitCode == 0; // 0: the program was open already and took the files
                        if (File.Exists(marker) && File.GetLastWriteTimeUtc(marker) != before)
                            return true;
                    }
                    return true; // a very slow PC: it is still starting
                }
            }
            catch (System.ComponentModel.Win32Exception)
            {
                return false; // Windows could not run this Python
            }
        }

        /// <summary>ToText.exe --install=cpu or --install=nvidia: for scripts and tests. What happens is in logs\setup.log.</summary>
        static int InstallWithoutWindow(string variant)
        {
            if (variant != Libraries.Cpu && variant != Libraries.Nvidia)
                return 2;
            try
            {
                new Installer().Run(variant, false);
                return 0;
            }
            catch (InstallException)
            {
                return 1; // already in the log
            }
        }
    }

    /// <summary>Where the program and its data are. The same rules as in vtekst\paths.py.</summary>
    static class Folders
    {
        public static readonly string Data = FindData();
        public static string Program;

        public static bool Usual { get { return string.IsNullOrEmpty(Environment.GetEnvironmentVariable("TOTEXT_DATA")); } }
        public static string Venv { get { return Path.Combine(Data, "venv"); } }
        public static string Python { get { return Path.Combine(Venv, "Scripts", "python.exe"); } }
        public static string PythonW { get { return Path.Combine(Venv, "Scripts", "pythonw.exe"); } }
        public static string SitePackages { get { return Path.Combine(Venv, "Lib", "site-packages"); } }
        public static string Settings { get { return Path.Combine(Data, "settings.ini"); } }
        public static string Log { get { return Path.Combine(Data, "logs", "setup.log"); } }

        static string FindData()
        {
            string custom = Environment.GetEnvironmentVariable("TOTEXT_DATA");
            if (!string.IsNullOrEmpty(custom))
                return Path.GetFullPath(custom);
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrEmpty(local))
                local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "VTekst"); // the name of the first version, the models are there
        }

        public static string FindProgram(out bool insideZip)
        {
            insideZip = false;
            string own = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            if (IsProgram(own))
                return own;
            // A double click inside a zip unpacks only this one file into the temporary folder of the user.
            string temporary = Path.GetFullPath(Path.GetTempPath()).TrimEnd('\\') + "\\";
            if ((own + "\\").StartsWith(temporary, StringComparison.OrdinalIgnoreCase)
                || own.IndexOf(".zip\\", StringComparison.OrdinalIgnoreCase) >= 0
                || own.EndsWith(".zip", StringComparison.OrdinalIgnoreCase))
            {
                insideZip = true;
                return null;
            }
            // A copy of ToText.exe on the desktop: the program wrote down where it was started last.
            try
            {
                string remembered = File.ReadAllText(Path.Combine(Data, "program_folder.txt"), Encoding.UTF8).Trim();
                if (remembered.Length > 0 && IsProgram(remembered))
                    return remembered;
            }
            catch (Exception)
            {
            }
            return null;
        }

        static bool IsProgram(string folder)
        {
            return File.Exists(Path.Combine(folder, "run.pyw"))
                && File.Exists(Path.Combine(folder, "pyproject.toml"))
                && File.Exists(Path.Combine(folder, "uv.lock"));
        }
    }

    static class CommandLine
    {
        public static string Join(IEnumerable<string> args)
        {
            var line = new StringBuilder();
            foreach (string arg in args)
                line.Append(' ').Append(Quote(arg));
            return line.ToString();
        }

        /// <summary>Quotes by the rules of Windows: backslashes before a quote are doubled.</summary>
        public static string Quote(string arg)
        {
            var quoted = new StringBuilder("\"");
            int slashes = 0;
            foreach (char c in arg)
            {
                if (c == '\\')
                {
                    slashes++;
                    continue;
                }
                quoted.Append('\\', c == '"' ? slashes * 2 + 1 : slashes);
                quoted.Append(c);
                slashes = 0;
            }
            return quoted.Append('\\', slashes * 2).Append('"').ToString();
        }
    }
}
