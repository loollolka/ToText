using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace ToText
{
    /// <summary>The window before the first start: says what will be downloaded, downloads it, shows how far it is.</summary>
    sealed class SetupForm : Form
    {
        enum Page { Choose, Work, Failed, Message }

        const int WindowWidth = 560, Margins = 32;

        readonly Libraries libraries;
        readonly bool asked; // opened from the menu of the program, not because something is missing
        readonly Font head = Ui.Sans(20, true), body = Ui.Sans(14, false), small = Ui.Sans(13, false), mono = Ui.Mono(12);
        readonly PushButton go = new PushButton(true), other = new PushButton(false);
        readonly Choice nvidia = new Choice(), cpu = new Choice();
        readonly Tick explorer = new Tick();
        readonly Bar bar = new Bar();
        readonly LanguageButton english = new LanguageButton("EN"), russian = new LanguageButton("RU");
        GraphicsCard card = new GraphicsCard { Problem = "" };
        bool cardKnown;
        Page page = Page.Choose;
        Installer installer;
        string status = "", detail = "", problem = "", messageTitle = "";

        public bool Finished { get; private set; }
        public bool ExplorerMenu { get { return explorer.Checked; } }

        // Made-up values for the pictures in the documentation.
        internal double ShownFree = -2;
        internal bool Picture;

        /// <summary>Only says something, with a button to close it.</summary>
        public SetupForm(string title, string text) : this(new Libraries(), false)
        {
            page = Page.Message;
            messageTitle = title;
            problem = text;
            AcceptButton = CancelButton = other;
            Arrange();
        }

        public SetupForm(Libraries libraries, bool asked)
        {
            this.libraries = libraries;
            this.asked = asked;
            Text = "ToText";
            try
            {
                Icon = Icon.ExtractAssociatedIcon(System.Reflection.Assembly.GetExecutingAssembly().Location);
            }
            catch (ArgumentException)
            {
                // It does not work for programs on a network drive.
            }
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.None;
            BackColor = Ui.Page;
            ForeColor = Ui.Text;
            DoubleBuffered = true;

            english.Click += delegate { ChangeLanguage("en"); };
            russian.Click += delegate { ChangeLanguage("ru"); };

            nvidia.Enabled = false;
            cpu.Checked = true;
            go.Click += delegate { StartWork(); };
            other.Click += delegate { OtherClicked(); };
            AcceptButton = go;
            Controls.AddRange(new Control[] { nvidia, cpu, explorer, go, other, bar, english, russian });
            Arrange();
        }

        protected override bool ShowWithoutActivation { get { return Picture; } }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            Ui.DarkTitle(this);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            if (Picture || page == Page.Message)
                return;
            // nvidia-smi may take a few seconds to answer.
            ThreadPool.QueueUserWorkItem(delegate
            {
                GraphicsCard found = GraphicsCard.Find();
                Later(delegate { ShowCard(found); });
            });
        }

        internal void ShowCard(GraphicsCard found)
        {
            card = found;
            cardKnown = true;
            nvidia.Enabled = found.Usable;
            bool preferCard = found.Usable && libraries.Variant != Libraries.Cpu; // the earlier choice stays
            nvidia.Checked = preferCard;
            cpu.Checked = !preferCard;
            Arrange();
        }

        void ChangeLanguage(string code)
        {
            Loc.UseAndSave(code);
            if (page != Page.Work)
                Arrange();
        }

        void Later(MethodInvoker action)
        {
            try
            {
                if (IsHandleCreated && !IsDisposed)
                    BeginInvoke(action);
            }
            catch (InvalidOperationException)
            {
                // The window has just been closed.
            }
        }

        // ---------------------------------------------------------------- texts

        string Headline()
        {
            if (page == Page.Work) return Loc.T("Устанавливаю", "Installing");
            if (page == Page.Failed) return Loc.T("Установка не закончена", "The installation did not finish");
            if (page == Page.Message) return messageTitle;
            if (asked) return Loc.T("Библиотеки программы", "Libraries of the program");
            if (libraries.State == LibraryState.Outdated) return Loc.T("Новой версии нужны новые библиотеки", "The new version needs newer libraries");
            if (libraries.State == LibraryState.Interrupted) return Loc.T("Установка не была закончена", "The installation was not finished");
            if (libraries.State == LibraryState.Broken) return Loc.T("Программа не запустилась", "The program did not start");
            return Loc.T("Перед первым запуском", "Before the first start");
        }

        string Explanation()
        {
            if (page == Page.Work)
                return Loc.T("Пока идёт скачивание, компьютером можно пользоваться. ToText откроется сам.",
                             "You can use the PC while this is running. ToText opens by itself.");
            if (page == Page.Failed || page == Page.Message) return problem;
            if (asked)
                return (libraries.Variant == Libraries.Nvidia
                        ? Loc.T("Сейчас стоит вариант для видеокарты NVIDIA. ", "Now installed: the variant for the NVIDIA card. ")
                        : libraries.Variant == Libraries.Cpu
                        ? Loc.T("Сейчас стоит вариант для процессора. ", "Now installed: the variant for the processor. ") : "")
                    + Loc.T("Здесь можно выбрать другой или поставить тот же заново, если программа работает с ошибками.",
                            "Here you can choose the other one, or install the same one again if the program does not work properly.");
            if (libraries.State == LibraryState.Broken)
                return Loc.T("Обычно помогает поставить её библиотеки заново. Настройки и модели речи останутся как есть.",
                             "Usually it helps to install its libraries again. Your settings and speech models stay as they are.")
                    + (string.IsNullOrEmpty(libraries.Reason) ? "" : "\n" + (libraries.Reason.Length > 240 ? libraries.Reason.Substring(0, 240) + "…" : libraries.Reason));
            if (libraries.State == LibraryState.Outdated)
                return Loc.T("Настройки и модели речи останутся как есть, скачаются только библиотеки.",
                             "Your settings and speech models stay as they are, only the libraries are downloaded.");
            return Loc.T("Программе нужны Python и библиотеки: распознавание речи, загрузчик видео, само окно. Они скачаются один раз "
                       + "с официальных сайтов в вашу папку пользователя. Права администратора не нужны, система не меняется.",
                         "The program needs Python and some libraries: speech recognition, the video downloader, the window itself. They are "
                       + "downloaded once from the official sites into your user folder. No administrator rights, no changes to the system.");
        }

        string Sizes(string variant)
        {
            return string.Format(Loc.T("Скачается около {0}, на диске займёт {1}.", "Downloads about {0}, takes {1} on the disk."),
                Installer.Download(variant) < 1e9 ? Loc.Megabytes(Installer.Download(variant)) : Loc.Gigabytes(Installer.Download(variant)),
                Loc.Gigabytes(Installer.Disk(variant)));
        }

        string ModelNote()
        {
            return Loc.T("Модель речи скачается отдельно, при первой записи: 1,6\u00a0ГБ («Быстро») или 3,1\u00a0ГБ («Точно»).",
                         "The speech model is downloaded separately, with the first recording: 1.6\u00a0GB (Fast) or 3.1\u00a0GB (Accurate).");
        }

        string FolderLine()
        {
            double free = ShownFree > -2 ? ShownFree : Installer.FreeSpace();
            return (Picture || Folders.Usual ? @"%LOCALAPPDATA%\VTekst" : Folders.Data) + (free >= 0 ? Loc.T("  ·  свободно ", "  ·  ") + Loc.Gigabytes(free) + Loc.T("", " free") : "");
        }

        // ---------------------------------------------------------------- layout

        void Arrange()
        {
            int left = Ui.Px(Margins), width = Ui.Px(WindowWidth - 2 * Margins), y = Ui.Px(24);
            SuspendLayout();

            russian.Current = Loc.Language == "ru";
            english.Current = !russian.Current;
            russian.Visible = english.Visible = page != Page.Work && page != Page.Message;
            russian.Location = new Point(left + width - russian.Width, y + (head.Height - russian.Height) / 2);
            english.Location = new Point(russian.Left - english.Width, russian.Top);

            // "Visible" of a control answers false until the window is shown, so it is not asked here.
            bool choose = page == Page.Choose, work = page == Page.Work;
            bool offerExplorer = choose && libraries.State == LibraryState.Missing; // later it is in the menu of the program
            y += head.Height + Ui.Px(8) + Ui.TextHeight(Explanation(), body, width) + Ui.Px(20);
            nvidia.Visible = cpu.Visible = choose;
            bar.Visible = work;
            explorer.Visible = offerExplorer;
            if (choose)
            {
                nvidia.Width = cpu.Width = width;
                nvidia.Say(Loc.T("Видеокарта NVIDIA", "NVIDIA graphics card"),
                    !cardKnown ? Loc.T("Проверяю, есть ли она…", "Checking whether there is one…")
                    : card.Usable
                        ? card.Name + ", " + Loc.Number(Math.Round(card.MemoryBytes / 1073741824), 0) + Loc.T("\u00a0ГБ. В несколько раз быстрее процессора. ", "\u00a0GB. Several times faster than the processor. ") + Sizes(Libraries.Nvidia)
                        : card.Problem);
                cpu.Say(Loc.T("Только процессор", "Processor only"),
                    Loc.T("Подходит любому ПК, но длинные записи занимают много времени. ", "Works on any PC, but long recordings take a long time. ") + Sizes(Libraries.Cpu));
                nvidia.Location = new Point(left, y);
                y += nvidia.Height + Ui.Px(8);
                cpu.Location = new Point(left, y);
                y += cpu.Height + Ui.Px(16);
                if (offerExplorer)
                {
                    explorer.Text = Loc.T("Добавить «Конвертировать в txt» в меню правой кнопки у файлов",
                                          "Add “Convert to txt” to the right-click menu of files");
                    explorer.SetBounds(left, y, width, explorer.Height);
                    y += explorer.Height + Ui.Px(16);
                }
                y += Ui.TextHeight(ModelNote(), small, width) + Ui.Px(8) + mono.Height + Ui.Px(24);
            }
            else if (work)
            {
                bar.SetBounds(left, y, width, bar.Height);
                y += bar.Height + Ui.Px(12) + body.Height + Ui.Px(4) + mono.Height + Ui.Px(24);
            }

            bool onlyOther = work || page == Page.Message;
            go.Visible = !onlyOther;
            go.Text = page == Page.Failed ? Loc.T("Попробовать ещё раз", "Try again")
                : asked || libraries.State == LibraryState.Broken ? Loc.T("Установить", "Install")
                : Loc.T("Скачать и запустить", "Download and start");
            other.Text = work ? Loc.T("Отменить", "Cancel")
                : page == Page.Failed ? Loc.T("Открыть журнал", "Open the log")
                : Loc.T("Закрыть", "Close");
            go.FitWidth();
            other.FitWidth();
            go.Location = new Point(left + width - go.Width, y);
            other.Location = new Point((onlyOther ? left + width : go.Left - Ui.Px(8)) - other.Width, y);
            ClientSize = new Size(Ui.Px(WindowWidth), y + go.Height + Ui.Px(24));
            ResumeLayout();
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            int left = Ui.Px(Margins), width = Ui.Px(WindowWidth - 2 * Margins), y = Ui.Px(24);
            TextRenderer.DrawText(g, Headline(), head, new Point(left, y), Ui.Text, TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
            y += head.Height + Ui.Px(8);
            string text = Explanation();
            int height = Ui.TextHeight(text, body, width);
            TextRenderer.DrawText(g, text, body, new Rectangle(left, y, width, height), page == Page.Failed ? Ui.Text : Ui.Secondary, Ui.Wrap);
            if (page == Page.Choose)
            {
                y = go.Top - Ui.Px(24) - mono.Height;
                TextRenderer.DrawText(g, FolderLine(), mono, new Rectangle(left, y, width, mono.Height), Ui.Muted,
                    TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding | TextFormatFlags.PathEllipsis);
                height = Ui.TextHeight(ModelNote(), small, width);
                TextRenderer.DrawText(g, ModelNote(), small, new Rectangle(left, y - Ui.Px(8) - height, width, height), Ui.Secondary, Ui.Wrap);
            }
            else if (page == Page.Work)
            {
                y = bar.Bottom + Ui.Px(12);
                TextRenderer.DrawText(g, status, body, new Rectangle(left, y, width, body.Height), Ui.Text,
                    TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis);
                TextRenderer.DrawText(g, detail, mono, new Rectangle(left, y + body.Height + Ui.Px(4), width, mono.Height), Ui.Muted,
                    TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis);
            }
        }

        // ---------------------------------------------------------------- work

        void StartWork()
        {
            string variant = nvidia.Checked && nvidia.Enabled ? Libraries.Nvidia : Libraries.Cpu;
            bool again = variant == libraries.Variant
                && (libraries.State == LibraryState.Broken || (asked && libraries.State == LibraryState.Ready));
            page = Page.Work;
            status = Loc.T("Начинаю", "Starting");
            detail = "";
            bar.Value = 0;
            Arrange();
            installer = new Installer();
            installer.Progress += delegate(string text, string part, double value)
            {
                Later(delegate { ShowProgress(text, part, value); });
            };
            Installer current = installer;
            var thread = new Thread(delegate()
            {
                try
                {
                    current.Run(variant, again);
                    Later(delegate { Finished = true; Close(); });
                }
                catch (OperationCanceledException)
                {
                    Later(delegate { page = Page.Choose; Arrange(); });
                }
                catch (InstallException error)
                {
                    Later(delegate { problem = error.Message; page = Page.Failed; Arrange(); });
                }
            });
            thread.IsBackground = true;
            thread.Start();
        }

        internal void ShowProgress(string text, string part, double value)
        {
            if (Picture)
            {
                page = Page.Work;
                Arrange();
            }
            status = text + "  ·  " + Loc.Number(Math.Floor(value * 100), 0) + "%";
            detail = part;
            bar.Value = value;
            Invalidate();
        }

        void OtherClicked()
        {
            if (page == Page.Work)
            {
                other.Enabled = false;
                status = Loc.T("Останавливаю", "Stopping");
                Invalidate();
                installer.Cancel();
                other.Enabled = true;
            }
            else if (page == Page.Failed)
            {
                if (File.Exists(Folders.Log))
                    Process.Start("notepad.exe", CommandLine.Quote(Folders.Log));
            }
            else
                Close();
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (page == Page.Work && !Finished && installer != null)
                installer.Cancel(); // the download goes on from here next time
            base.OnFormClosing(e);
        }
    }

    /// <summary>ToText.exe --shots &lt;folder&gt; --lang=en: pictures of the setup window with made-up values.
    /// The window is drawn outside of the screen and does not take the focus.</summary>
    static class Shots
    {
        public static int Make(string folder)
        {
            Directory.CreateDirectory(folder);
            Ui.Dark = true;
            Ui.Load();
            Ui.Scale = 2;
            Save(folder, "Setup.png", false);
            Save(folder, "SetupProgress.png", true);
            return 0;
        }

        static void Save(string folder, string name, bool progress)
        {
            using (var form = new SetupForm(new Libraries { State = LibraryState.Missing }, false))
            {
                form.Picture = true;
                form.ShownFree = 214.6e9;
                form.StartPosition = FormStartPosition.Manual;
                form.Location = new Point(-20000, -20000);
                form.ShowInTaskbar = false;
                form.ShowCard(new GraphicsCard { Name = "NVIDIA GeForce RTX 3060", MemoryBytes = 12 * 1073741824.0 });
                if (progress)
                    form.ShowProgress(Loc.T("Скачиваю и распаковываю библиотеки", "Downloading and unpacking the libraries"), "pyside6-essentials", 0.46);
                form.Show();
                Application.DoEvents();
                using (var picture = new Bitmap(form.ClientSize.Width, form.ClientSize.Height))
                {
                    // DrawToBitmap includes the frame, so the picture is moved by its size.
                    Point client = form.PointToScreen(Point.Empty);
                    using (var whole = new Bitmap(form.Width, form.Height))
                    {
                        form.DrawToBitmap(whole, new Rectangle(0, 0, whole.Width, whole.Height));
                        using (Graphics g = Graphics.FromImage(picture))
                            g.DrawImageUnscaled(whole, form.Left - client.X, form.Top - client.Y);
                    }
                    picture.Save(Path.Combine(folder, name), System.Drawing.Imaging.ImageFormat.Png);
                }
                form.Close();
            }
        }
    }
}
