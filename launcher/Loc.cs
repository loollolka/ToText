using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace ToText
{
    /// <summary>English and Russian, with the same rules as vtekst\i18n.py: English for new users,
    /// Russian for settings that were saved by the first version, which had no other language.</summary>
    static class Loc
    {
        const string Key = "interface";
        static bool russian = Saved() == "ru";

        public static string Language { get { return russian ? "ru" : "en"; } }

        public static string T(string ru, string en)
        {
            return russian ? ru : en;
        }

        /// <summary>1.6 in English, 1,6 in Russian.</summary>
        public static string Number(double value, int digits)
        {
            string text = value.ToString("F" + digits, System.Globalization.CultureInfo.InvariantCulture);
            return russian ? text.Replace('.', ',') : text;
        }

        public static string Gigabytes(double bytes)
        {
            return Number(bytes / 1e9, 1) + T("\u00a0ГБ", "\u00a0GB");
        }

        public static string Megabytes(double bytes)
        {
            return Number(bytes / 1e6, 0) + T("\u00a0МБ", "\u00a0MB");
        }

        public static void Use(string code)
        {
            russian = code == "ru";
        }

        /// <summary>The window of the program reads the same file, so it opens in the chosen language.</summary>
        public static void UseAndSave(string code)
        {
            Use(code);
            try
            {
                string text = File.Exists(Folders.Settings) ? File.ReadAllText(Folders.Settings, Encoding.UTF8) : "";
                string line = Key + "=" + Language;
                if (Regex.IsMatch(text, "^" + Key + "=.*$", RegexOptions.Multiline))
                    text = Regex.Replace(text, "^" + Key + "=[^\r\n]*", line, RegexOptions.Multiline);
                else if (text.Contains("[General]"))
                    text = text.Replace("[General]", "[General]\r\n" + line);
                else
                    text = "[General]\r\n" + line + "\r\n" + text;
                Directory.CreateDirectory(Folders.Data);
                File.WriteAllText(Folders.Settings, text, new UTF8Encoding(false));
            }
            catch (Exception)
            {
                // The choice still counts for this window.
            }
        }

        static string Saved()
        {
            try
            {
                if (!File.Exists(Folders.Settings))
                    return "en";
                string text = File.ReadAllText(Folders.Settings, Encoding.UTF8);
                Match found = Regex.Match(text, "^" + Key + "=(en|ru)", RegexOptions.Multiline);
                if (found.Success)
                    return found.Groups[1].Value;
                return text.Trim().Length > 0 ? "ru" : "en";
            }
            catch (Exception)
            {
                return "en";
            }
        }
    }
}
