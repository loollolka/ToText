// Запускалка программы «В текст»: маленький exe без окна консоли.
// Сама программа — на Python; этот exe находит её папку и запускает её.
// Собирается скриптом launcher\build.py встроенным в Windows компилятором C#.

using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("В текст")]
[assembly: AssemblyProduct("В текст")]
[assembly: AssemblyDescription("Аудио, видео, ссылки и документы — в текст")]
[assembly: AssemblyVersion("0.1.0.0")]
[assembly: AssemblyFileVersion("0.1.0.0")]

static class Launcher
{
    // Папка программы на момент сборки. Если программу перенесут, она сама
    // запишет новое место в program_folder.txt при первом запуске оттуда.
    const string BuiltFolder = @"__PROGRAM_FOLDER__";
    const string Title = "В текст";

    [STAThread]
    static int Main(string[] args)
    {
        string data = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VTekst");
        string folder = FindProgram(data);
        if (folder == null)
        {
            MessageBox.Show(
                "Не найдена папка программы «В текст».\n\n" +
                "Запустите «В текст.bat» из папки программы — после этого exe снова её найдёт.",
                Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }

        string python = Path.Combine(data, @"venv\Scripts\pythonw.exe");
        string arguments = JoinArguments(args);
        try
        {
            if (!Present(python))
            {
                // Первый запуск на этом компьютере: библиотеки ставит .bat.
                // Спрашиваем, чтобы скачивание не начиналось молча.
                DialogResult answer = MessageBox.Show(
                    "Не найдены библиотеки программы:\n" + python + "\n\n" +
                    "Установить их сейчас? Откроется окно установки, скачается около 3 ГБ.",
                    Title, MessageBoxButtons.YesNo, MessageBoxIcon.Question);
                if (answer != DialogResult.Yes)
                    return 1;
                string bat = Path.Combine(folder, "В текст.bat");
                Process.Start(new ProcessStartInfo(bat, arguments)
                {
                    WorkingDirectory = folder,
                    UseShellExecute = true,
                });
                return 0;
            }
            string script = Quote(Path.Combine(folder, "run.pyw"));
            Process.Start(new ProcessStartInfo(python, script + " " + arguments)
            {
                WorkingDirectory = folder,
                UseShellExecute = false,
            });
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show("Не удалось запустить программу:\n" + error.Message,
                Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    // Проверка наличия файла иногда на миг ошибается — перед «нет» смотрим ещё раз.
    static bool Present(string path)
    {
        for (int attempt = 0; attempt < 6; attempt++)
        {
            if (File.Exists(path))
                return true;
            System.Threading.Thread.Sleep(250);
        }
        return false;
    }

    static string FindProgram(string data)
    {
        try
        {
            string remembered = Path.Combine(data, "program_folder.txt");
            if (File.Exists(remembered))
            {
                string folder = File.ReadAllText(remembered, Encoding.UTF8).Trim();
                if (folder.Length > 0 && File.Exists(Path.Combine(folder, "run.pyw")))
                    return folder;
            }
        }
        catch (Exception)
        {
        }
        return File.Exists(Path.Combine(BuiltFolder, "run.pyw")) ? BuiltFolder : null;
    }

    static string JoinArguments(string[] args)
    {
        var line = new StringBuilder();
        foreach (string arg in args)
        {
            if (line.Length > 0)
                line.Append(' ');
            line.Append(Quote(arg));
        }
        return line.ToString();
    }

    // Кавычки по правилам Windows: обратные косые перед кавычкой удваиваются.
    static string Quote(string arg)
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
            if (c == '"')
            {
                quoted.Append('\\', slashes * 2 + 1);
                quoted.Append('"');
            }
            else
            {
                quoted.Append('\\', slashes);
                quoted.Append(c);
            }
            slashes = 0;
        }
        quoted.Append('\\', slashes * 2);
        quoted.Append('"');
        return quoted.ToString();
    }
}
