import { defineComponent } from "./define";

/**
 * Formulaire de contact : affiche le titre et la catégorie de l'annonce seulement si
 * « Publier aussi ma demande » est coché. Sans JavaScript, tous les champs restent visibles.
 */
export const contactPublish = () =>
  defineComponent({
    publish: false,
    init() {
      this.sync();
    },
    sync() {
      const checkbox = this.$root.querySelector<HTMLInputElement>('input[name="publish"]');
      this.publish = Boolean(checkbox?.checked);
    },
  });
