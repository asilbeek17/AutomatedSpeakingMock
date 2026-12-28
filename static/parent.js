"use strict";
// Have a native speaker and a lawyer check the Uzbek and Russian text before launch.
const TEXT = {
  uz: {
    title: "Ota-ona yoki vasiy roziligi",
    intro: (name) => `${name} SpeakingMock saytida ingliz tilidan og‘zaki sinov imtihonini topshirmoqchi. Yoshi 18 ga to‘lmagani uchun sizning roziligingiz kerak.`,
    points: [
      "Imtihon paytida farzandingizning ovozi yozib olinadi. Kamera tasviri yozib olinmaydi va saqlanmaydi.",
      "Savollarni sun’iy intellekt asosidagi imtihon oluvchi beradi. Ballar taxminiy bo‘lib, rasmiy IELTS natijasi emas.",
      "Ovoz va uning matni nutqni tahlil qilish va baholash uchun Google, Microsoft va Anthropic xizmatlariga yuboriladi. Ular ma’lumotlarni boshqa davlatlarda qayta ishlashi mumkin.",
      "Farzandingiz maktab yoki o‘quv markaziga qo‘shilsa, u yerdagi o‘qituvchilar natijalarni ko‘rishi va yozuvlarni eshitishi mumkin.",
      "Yozuvlar farzandingiz yoki siz o‘chirmaguningizcha saqlanadi.",
      "Rozilikni istalgan vaqtda shu havola orqali qaytarib olishingiz mumkin. Shunda barcha yozuvlar va natijalar o‘chiriladi.",
    ],
    name: "To‘liq ismingiz", relation: "Siz farzandga kimsiz?", mother: "Onasi", father: "Otasi", guardian: "Vasiysi",
    agree: "Men ushbu o‘quvchining ota-onasi yoki qonuniy vasiysiman. Yuqoridagilarni o‘qib chiqdim va ovozi yozib olinishi, boshqa davlatlarda qayta ishlanishi hamda sun’iy intellekt yordamida baholanishiga roziman.",
    submit: "Roziman", done: "Rozilik berilgan", doneText: (name) => `${name} endi imtihon topshirishi mumkin. Rozilikni qaytarib olish uchun bu havolani saqlab qo‘ying.`,
    withdraw: "Rozilikni qaytarib olish", sure: "Rozilik qaytarib olinsinmi? Barcha yozuvlar va natijalar butunlay o‘chiriladi.",
    withdrawn: "Rozilik qaytarib olindi. Yozuvlar va natijalar o‘chirildi.",
    busy: "Rozilik qaytarib olindi, ammo bitta imtihon hozir baholanmoqda. Uni ham o‘chirish uchun bir necha daqiqadan keyin quyidagi tugmani bosing.", again: "Qolgan yozuvlarni o‘chirish",
    invalid: "Bu havola yaroqsiz. Farzandingizdan yangi havola so‘rang.", missing: "To‘liq ismingizni yozing va rozilik katagini belgilang.", failed: "Xatolik yuz berdi. Keyinroq qayta urinib ko‘ring.",
  },
  ru: {
    title: "Согласие родителя или опекуна",
    intro: (name) => `${name} хочет пройти пробный устный экзамен по английскому языку на сайте SpeakingMock. Ученику нет 18 лет, поэтому нужно ваше согласие.`,
    points: [
      "Во время экзамена записывается голос ребёнка. Изображение с камеры не записывается и не хранится.",
      "Вопросы задаёт экзаменатор на основе искусственного интеллекта. Баллы приблизительные и не являются официальным результатом IELTS.",
      "Голос и его расшифровка отправляются в сервисы Google, Microsoft и Anthropic для анализа речи и оценки. Они могут обрабатывать данные в других странах.",
      "Если ребёнок присоединится к школе или учебному центру, преподаватели смогут видеть его результаты и слушать записи.",
      "Записи хранятся, пока их не удалит ребёнок или вы.",
      "Вы можете отозвать согласие в любое время по этой же ссылке. Тогда все записи и результаты будут удалены.",
    ],
    name: "Ваше полное имя", relation: "Кем вы приходитесь ребёнку?", mother: "Мать", father: "Отец", guardian: "Опекун",
    agree: "Я родитель или законный опекун этого ученика. Я прочитал(а) всё выше и согласен (согласна) на запись голоса, его обработку в других странах и оценку с помощью искусственного интеллекта.",
    submit: "Даю согласие", done: "Согласие получено", doneText: (name) => `${name} теперь может проходить экзамен. Сохраните эту ссылку, чтобы при желании отозвать согласие.`,
    withdraw: "Отозвать согласие", sure: "Отозвать согласие? Все записи и результаты будут удалены навсегда.",
    withdrawn: "Согласие отозвано. Записи и результаты удалены.",
    busy: "Согласие отозвано, но один экзамен сейчас оценивается. Чтобы удалить и его, нажмите кнопку ниже через несколько минут.", again: "Удалить оставшиеся записи",
    invalid: "Ссылка недействительна. Попросите у ребёнка новую.", missing: "Укажите полное имя и отметьте согласие.", failed: "Произошла ошибка. Попробуйте позже.",
  },
  en: {
    title: "Permission from a parent or guardian",
    intro: (name) => `${name} would like to take a practice English speaking test on SpeakingMock. They are under 18, so we need your permission.`,
    points: [
      "Your child’s voice is recorded during the test. The camera picture is not recorded or stored.",
      "An AI examiner asks the questions. The bands are estimates and not an official IELTS result.",
      "The voice and its transcript are sent to services from Google, Microsoft and Anthropic for speech analysis and grading. They may process the data in other countries.",
      "If your child joins a school, its teachers can see the results and listen to the recordings.",
      "Recordings are kept until your child or you delete them.",
      "You can withdraw your permission at any time with this same link. All recordings and results are then deleted.",
    ],
    name: "Your full name", relation: "Your relationship to the child", mother: "Mother", father: "Father", guardian: "Guardian",
    agree: "I am a parent or legal guardian of this student. I have read the information above and agree to their voice being recorded, processed in other countries and graded by AI.",
    submit: "I give permission", done: "Permission given", doneText: (name) => `${name} can now take a test. Keep this link in case you want to withdraw your permission.`,
    withdraw: "Withdraw permission", sure: "Withdraw your permission? All recordings and results will be deleted for good.",
    withdrawn: "Your permission is withdrawn. The recordings and results are deleted.",
    busy: "Your permission is withdrawn, but one test is being graded now. To delete it too, press the button below in a few minutes.", again: "Delete the remaining recordings",
    invalid: "This link is not valid. Ask your child for a new one.", missing: "Please enter your full name and tick the box to agree.", failed: "Something went wrong. Please try again later.",
  },
};
const token = location.hash.slice(1);
const content = document.getElementById("content");
let language = "uz", view = null, student = "";

function el(tag, text) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  return node;
}
function post(action, body) {
  return fetch(`/api/parent/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, ...body }) });
}
function button(label, quiet, onClick) {
  const node = el("button", label);
  if (quiet) node.className = "quiet";
  node.onclick = async () => {
    node.disabled = true;
    try { await onClick(); } catch { alert(TEXT[language].failed); }
    node.disabled = false;
  };
  return node;
}
async function withdraw() {
  const response = await post("withdraw");
  if (!response.ok && response.status !== 409) throw new Error();
  view = response.ok ? "withdrawn" : "busy";
  draw();
}

function form(t) {
  const node = el("form"), points = el("ul"), nameLabel = el("label", t.name), name = el("input");
  const relationLabel = el("label", t.relation), relation = el("select"), agreeLabel = el("label"), agree = el("input");
  const error = el("p"), submit = el("button", t.submit);
  node.className = "setup";
  points.append(...t.points.map((p) => el("li", p)));
  name.id = "parent-name"; name.autocomplete = "name"; name.maxLength = 100;
  nameLabel.append(name);
  for (const value of ["mother", "father", "guardian"]) relation.append(new Option(t[value], value));
  relationLabel.append(relation);
  agree.type = "checkbox"; agree.id = "parent-agree";
  agreeLabel.append(agree, " " + t.agree);
  error.className = "error"; error.setAttribute("role", "alert");
  node.append(points, nameLabel, relationLabel, agreeLabel, error, submit);
  node.noValidate = true;
  node.onsubmit = async (event) => {
    event.preventDefault();
    error.textContent = "";
    if (name.value.trim().length < 3 || !agree.checked) { error.textContent = t.missing; return; }
    submit.disabled = true;
    const response = await post("approve", { name: name.value, relationship: relation.value, language, agree: true }).catch(() => null);
    submit.disabled = false;
    if (!response?.ok) { error.textContent = t.failed; return; }
    view = "approved";
    draw();
  };
  return node;
}

function draw() {
  const t = TEXT[language];
  document.documentElement.lang = language;
  for (const b of document.querySelectorAll("[data-lang]")) b.setAttribute("aria-pressed", b.dataset.lang === language);
  const nodes = {
    form: () => [el("h1", t.title), el("p", t.intro(student)), form(t)],
    approved: () => [el("h1", t.done), el("p", t.doneText(student)), button(t.withdraw, true, async () => { if (confirm(t.sure)) await withdraw(); })],
    withdrawn: () => [el("h1", t.title), el("p", t.withdrawn)],
    busy: () => [el("h1", t.title), el("p", t.busy), button(t.again, false, withdraw)],
    invalid: () => [el("h1", t.title), el("p", t.invalid)],
    failed: () => [el("h1", t.title), el("p", t.failed)],
  };
  content.replaceChildren(...nodes[view]());
}
for (const b of document.querySelectorAll("[data-lang]")) b.onclick = () => { language = b.dataset.lang; draw(); };

(async () => {
  const response = await post("view").catch(() => null);
  if (response?.ok) {
    const info = await response.json();
    student = info.student;
    view = info.approved ? "approved" : "form";
  } else {
    view = response?.status === 404 ? "invalid" : "failed";
  }
  draw();
})();
